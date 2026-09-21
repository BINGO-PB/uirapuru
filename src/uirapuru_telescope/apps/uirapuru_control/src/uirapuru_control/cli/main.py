"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/cli/main.py

Typer CLI entry point for uirapuru_control.

- ``run`` (Fase 6/7) parses an observation plan (``observation.toml``), builds
  the control stack (composition root) and executes the planned observations
  spawning ``uirapuru_orchestrator`` (simulate) as the acquisition software.
  Fase 7 adds operation/robustness: ``--daemon`` (double-fork + PID file),
  ``SIGTERM``/``SIGINT`` ordered shutdown (stop the AS, then the HTTP server),
  single-instance guard via the PID file, and safe recovery — a stale
  interrupted session (persisted non-terminal state) is aborted before start.
- ``status`` (Fase 7) shows the persisted last control state; an interrupted
  session is reported and can be aborted consistently with ``--abort``.
- ``check-remote`` validates the SSH target (Fase 5).
- ``skarab`` groups the SKARAB field operations the operator drives by hand:
  ``stats`` (read-only), ``acquire`` (configure + enunciate the stream),
  ``stop`` and ``session`` (the whole observation in one command). They speak
  the same contract ``make pipeline_run`` uses in the field.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import json
import os
import signal
from pathlib import Path

import typer

from uirapuru_control.config import Settings
from uirapuru_control.domain.models import SkarabConfig, SkarabOperationResult
from uirapuru_control.domain.plan import ObservationPlan, load_observation_plan
from uirapuru_control.domain.states import ControlState, is_terminal
from uirapuru_control.ports.controller import SkarabControllerPort

app = typer.Typer(
    name="uirapuru_control",
    help="Uirapuru control application: scheduler, telemetry and metrics for SKARAB observations.",
)

skarab_app = typer.Typer(
    name="skarab",
    help=(
        "SKARAB field operations on the board the plan names: stats (read-only), "
        "acquire (configure + enunciate the stream), stop, and session (the whole "
        "observation: acquire, receive, record and register)."
    ),
    no_args_is_help=True,
)
app.add_typer(skarab_app, name="skarab")


class _RunContext:
    """Shared stop flag between the signal handler and the run loop."""

    def __init__(self) -> None:
        self.stop_requested = False


def _load_settings(plan: Path) -> Settings:
    """Resolve the control-plane settings from the observation plan.

    ``observation.toml`` is the single source of truth: its
    ``control``/``scheduler``/``launcher``/``metrics``/``telemetry`` sections
    are the settings, and a plan that omits one gets that section's defaults.
    """
    settings: Settings = load_observation_plan(plan).settings()
    return settings


def _require_plan(plan: Path | None) -> Path:
    """Return the plan path or fail with the flag to pass."""
    if plan is None:
        raise typer.BadParameter(
            "this command reads its settings from the observation plan; pass "
            "--plan <observation.toml>"
        )
    return plan


def _live_pid(pid_file: str) -> int | None:
    """Return the PID stored at ``pid_file`` when the process is alive."""
    from uirapuru_control.adapters.daemon import read_pid_file

    pid = read_pid_file(pid_file)
    if pid is None:
        return None
    try:
        os.kill(pid, 0)
    except OSError:
        return None
    return pid


def _run_plan(
    settings: Settings,
    plan: ObservationPlan,
    *,
    output_dir: Path | None,
    db_url: str | None,
    simulate: bool,
    pid_file: str,
) -> int:
    """Execute the observations of ``plan``; return the process exit code."""
    from uirapuru_control.adapters.daemon import remove_pid_file
    from uirapuru_control.application.launch import build_observation_metadata
    from uirapuru_control.domain.models import build_acquisition_spec
    from uirapuru_control.domain.plan import build_observation_requests
    from uirapuru_control.factory import build_control_stack

    plan_obj = plan
    requests = build_observation_requests(plan_obj)
    if not requests:
        message = "plan has no observations"
        typer.echo(message)
        return 1
    session_dir = plan_obj.session.output_dir
    base = output_dir or (Path(session_dir) if session_dir else None)
    base = (base or Path.cwd()).resolve()
    base.mkdir(parents=True, exist_ok=True)
    # one SDHDF file per session: the sky pass creates it, the calibration
    # passes append their calibrator data to the same file
    session_output = base / f"{plan_obj.session.name}.hdf"

    stack = build_control_stack(settings, db_url=db_url, simulate=simulate)
    context = _RunContext()
    scheduler = stack.scheduler

    def _on_signal(signum: int, frame: object) -> None:
        """Request an ordered stop of the running observation (or the loop)."""
        del signum, frame
        context.stop_requested = True
        if scheduler.running:
            scheduler.request_stop()

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    stack.write_pid(pid_file)

    # safe recovery: a stale interrupted session (non-terminal persisted state)
    # is aborted before a new observation starts
    persisted = stack.state_store.load()
    if persisted is not None:
        state_text = persisted.get("state")
        state = ControlState(str(state_text)) if isinstance(state_text, str) else None
        try:
            if state is not None and not is_terminal(state):
                observation = persisted.get("observation")
                observation_name = str(observation) if isinstance(observation, str) else None
                warning = (
                    f"previous session interrupted (state={state.value} "
                    f"observation={observation_name}); aborting stale state before start"
                )
                stack.log.warning(warning)
                typer.echo(warning)
                stack.state_store.save(
                    state=ControlState.ABORTED,
                    observation=observation_name,
                    message="recovered: interrupted session aborted",
                )
        except (ValueError, OSError):
            pass

    stack.metrics_server.start()
    try:
        for request in requests:
            if context.stop_requested:
                break
            output = session_output
            metadata = build_observation_metadata(request)
            spec = build_acquisition_spec(request, output_path=str(output), metadata=metadata)
            # where the device profiles live is a fact of the machine running
            # the SKARAB software, so it comes from the launcher section
            spec = spec.model_copy(update={"device_profile_dir": settings.launcher.profile_dir})
            result = scheduler.run_observation(request, spec)
            summary = result.model_dump(mode="json")
            typer.echo(json.dumps(summary, sort_keys=True))
            if result.state in (ControlState.ABORTED, ControlState.ERROR):
                return 1
            if context.stop_requested:
                break
        return 0
    finally:
        stack.shutdown()  # ordered: stop the AS already done -> HTTP server
        remove_pid_file(pid_file)


@app.command()
def run(
    plan: Path | None = typer.Option(
        None, "--plan", help="Observation plan TOML (observation.toml)."
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Resolve and print the configuration, then exit."
    ),
    output_dir: Path | None = typer.Option(
        None, "--output-dir", help="Directory for the SDHDF output files."
    ),
    db_url: str | None = typer.Option(None, "--db-url", help="Catalog database URL."),
    simulate: bool = typer.Option(
        True, "--simulate/--no-simulate", help="Run the acquisition in loopback (no hardware)."
    ),
    daemon: bool = typer.Option(
        False, "--daemon", help="Detach into the background (double-fork + PID file)."
    ),
    pid_file: str | None = typer.Option(
        None, "--pid-file", help="Override the PID file path (default: control.pid_file)."
    ),
) -> None:
    """Run the control scheduler over an observation plan (Fase 6/7)."""
    plan_obj = load_observation_plan(_require_plan(plan))
    settings = plan_obj.settings()
    if dry_run:
        payload = json.dumps(
            {
                "plan": plan_obj.session.name,
                "settings": settings.model_dump(mode="json"),
            },
            indent=2,
            sort_keys=True,
        )
        typer.echo(payload)
        return
    pid_target = pid_file or settings.control.pid_file

    # single-instance guard: refuse when another control process is alive
    live = _live_pid(pid_target)
    if live is not None:
        message = f"another uirapuru_control is running (pid {live}); refusing to start"
        typer.echo(message)
        raise typer.Exit(code=1)

    if daemon:
        from uirapuru_control.adapters.daemon import daemonize

        daemonize()

    code = _run_plan(
        settings,
        plan_obj,
        output_dir=output_dir,
        db_url=db_url,
        simulate=simulate,
        pid_file=pid_target,
    )
    if code:
        raise typer.Exit(code=code)


@app.command()
def status(
    plan: Path | None = typer.Option(
        None, "--plan", help="Observation plan TOML (observation.toml)."
    ),
    abort: bool = typer.Option(
        False, "--abort", help="Abort an interrupted (non-terminal) session consistently."
    ),
) -> None:
    """Show the persisted control state with safe recovery (Fase 7)."""
    from uirapuru_control.adapters.json_state import JsonStateStore

    settings = _load_settings(_require_plan(plan))
    store = JsonStateStore(settings.control.state_path)
    record = store.load()
    if record is None:
        message = "no persisted state (idle)"
        typer.echo(message)
        return

    state_text = record.get("state")
    state = ControlState(str(state_text)) if isinstance(state_text, str) else None
    interrupted = state is None or not is_terminal(state)

    if abort:
        if not interrupted:
            message = f"state is terminal ({record.get('state')}); nothing to abort"
            typer.echo(message)
            return
        observation = record.get("observation")
        observation_name = str(observation) if isinstance(observation, str) else None
        store.save(
            state=ControlState.ABORTED,
            observation=observation_name,
            message="aborted by operator",
        )
        message = "interrupted session aborted (state reset to aborted)"
        typer.echo(message)
        return

    payload = json.dumps(record, sort_keys=True, indent=2)
    typer.echo(payload)
    if interrupted:
        message = "previous session was interrupted; run `status --abort` to recover"
        typer.echo(message)
        raise typer.Exit(code=1)


@app.command()
def check_remote(
    plan: Path | None = typer.Option(
        None, "--plan", help="Observation plan TOML (observation.toml)."
    ),
) -> None:
    """Validate the remote (SSH) target without starting an observation (Phase 5)."""
    settings = _load_settings(_require_plan(plan))
    launcher_cfg = settings.launcher
    if launcher_cfg.kind == "local":
        message = "launcher=local; nothing to check remotely"
        typer.echo(message)
        return
    if not launcher_cfg.host:
        raise typer.BadParameter("launcher.kind=ssh requires launcher.host")
    from uirapuru_control.adapters.ssh_launcher import SshLauncher

    ssh = SshLauncher(
        host=launcher_cfg.host,
        user=launcher_cfg.user,
        identity_file=launcher_cfg.identity_file,
    )
    ok = ssh.check(timeout_s=launcher_cfg.connect_timeout_s)
    target = f"{launcher_cfg.user}@{launcher_cfg.host}" if launcher_cfg.user else launcher_cfg.host
    if not ok:
        message = f"ssh target {target} is not reachable"
        typer.echo(message)
        raise typer.Exit(code=1)
    message = f"ssh target {target} is reachable"
    typer.echo(message)


# -------------------------- SKARAB field operations --------------------------


def _skarab_controller(settings: Settings, *, simulate: bool) -> SkarabControllerPort:
    """Build the SKARAB controller of one command: the field one, or loopback."""
    from uirapuru_control.factory import build_skarab_controller

    return build_skarab_controller(settings, simulate=simulate)


def _skarab_highlights(result: SkarabOperationResult) -> list[str]:
    """The few lines an operator reads before the whole report."""
    report = result.report
    lines: list[str] = []
    board = report.get("board")
    if isinstance(board, dict):
        version = board.get("embedded_software_version", "?")
        lines.append(f"board  : {board.get('host', '?')} (embedded software {version})")
        links = board.get("ethernet_links")
        if isinstance(links, dict):
            lines.append(f"links  : {links.get('raw', '?')}")
    design = report.get("design")
    if isinstance(design, dict):
        clock = design.get("clock_source", "?")
        lines.append(f"design : clk_src={clock} build={design.get('build_date', '?')}")
    adc = report.get("adc")
    if isinstance(adc, dict):
        lines.append(f"adc    : ddc_centre_freq={adc.get('actual_ddc_centre_freq', '?')} Hz")
    spead = report.get("spead")
    if isinstance(spead, dict):
        lines.append(f"spead  : {spead.get('destinations', '?')}")
    stream = report.get("stream")
    if isinstance(stream, dict):
        lines.append(
            f"stream : {stream.get('register', '?')} {stream.get('first', '?')}"
            f" -> {stream.get('second', '?')} (running={stream.get('running', '?')})"
        )
    return lines


def _echo_skarab(result: SkarabOperationResult, *, as_json: bool) -> None:
    """Print one operation: the raw report with ``--json``, else its summary."""
    if as_json and result.report:
        typer.echo(json.dumps(result.report, indent=2, sort_keys=True))
        return
    typer.echo(result.summary)
    for line in _skarab_highlights(result):
        typer.echo(line)
    for warning in result.warnings:
        typer.echo(f"warning: {warning}")


@skarab_app.command("stats")
def skarab_stats(
    plan: Path | None = typer.Option(
        None, "--plan", help="Observation plan TOML (observation.toml)."
    ),
    as_json: bool = typer.Option(False, "--json", help="Print the whole result object."),
    simulate: bool = typer.Option(
        False, "--simulate", help="Loopback: report a simulated board, contact nothing."
    ),
) -> None:
    """Read the board identity, links and running design (read-only)."""
    plan_obj = load_observation_plan(_require_plan(plan))
    controller = _skarab_controller(plan_obj.settings(), simulate=simulate)
    result = controller.stats()
    _echo_skarab(result, as_json=as_json)
    if not result.ok:
        raise typer.Exit(code=result.exit_code or 1)


@skarab_app.command("acquire")
def skarab_acquire(
    plan: Path | None = typer.Option(
        None, "--plan", help="Observation plan TOML (observation.toml)."
    ),
    as_json: bool = typer.Option(False, "--json", help="Print the whole result object."),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Print the operation that would run, then exit."
    ),
    simulate: bool = typer.Option(
        False, "--simulate", help="Loopback: configure a simulated board, contact nothing."
    ),
) -> None:
    """Configure the board and enunciate the stream (the field ``--acquire``)."""
    plan_obj = load_observation_plan(_require_plan(plan))
    settings = plan_obj.settings()
    profile = plan_obj.acquisition.device_profile
    upload = plan_obj.acquisition.upload_fpg
    if dry_run:
        from uirapuru_control.adapters.field_skarab_controller import FieldSkarabController

        field = FieldSkarabController(settings.skarab, settings.launcher)
        problem = field.preflight("acquire", profile)
        typer.echo(
            json.dumps(
                {
                    "profile": profile,
                    "payload": field.payload(profile),
                    "command": field.command("acquire", profile, upload=upload),
                    "upload_fpg": upload,
                    "problem": problem,
                },
                indent=2,
                sort_keys=True,
            )
        )
        if problem is not None:
            raise typer.Exit(code=2)
        return
    controller = _skarab_controller(settings, simulate=simulate)
    result = controller.acquire(SkarabConfig(profile=profile, upload=upload))
    _echo_skarab(result, as_json=as_json)
    if not result.ok:
        raise typer.Exit(code=result.exit_code or 1)


@skarab_app.command("stop")
def skarab_stop(
    plan: Path | None = typer.Option(
        None, "--plan", help="Observation plan TOML (observation.toml)."
    ),
    as_json: bool = typer.Option(False, "--json", help="Print the whole result object."),
    simulate: bool = typer.Option(
        False, "--simulate", help="Loopback: report a simulated board, contact nothing."
    ),
) -> None:
    """End the operation: disable the ADC data output (never reprograms)."""
    plan_obj = load_observation_plan(_require_plan(plan))
    controller = _skarab_controller(plan_obj.settings(), simulate=simulate)
    result = controller.stop()
    _echo_skarab(result, as_json=as_json)
    if not result.ok:
        raise typer.Exit(code=result.exit_code or 1)


@skarab_app.command("session")
def skarab_session(
    plan: Path | None = typer.Option(
        None, "--plan", help="Observation plan TOML (observation.toml)."
    ),
    output_dir: Path | None = typer.Option(
        None, "--output-dir", help="Directory for the SDHDF output files."
    ),
    db_url: str | None = typer.Option(None, "--db-url", help="Catalog database URL."),
    simulate: bool = typer.Option(
        True, "--simulate/--no-simulate", help="Run the acquisition in loopback (no hardware)."
    ),
    pid_file: str | None = typer.Option(
        None, "--pid-file", help="Override the PID file path (default: control.pid_file)."
    ),
) -> None:
    """The field session in one command: acquire, receive, record and register.

    The telescope-side counterpart of ``make session``: it drives the board
    with the ``[skarab]`` settings, receives the stream, writes the SDHDF file
    and registers the run and its products in the catalog. With
    ``--no-simulate`` the field pre-flight runs first, so a missing script,
    interpreter or payload fails before anything is started.
    """
    plan_obj = load_observation_plan(_require_plan(plan))
    settings = plan_obj.settings()
    if not simulate:
        from uirapuru_control.adapters.field_skarab_controller import FieldSkarabController

        field = FieldSkarabController(settings.skarab, settings.launcher)
        problem = field.preflight("acquire", plan_obj.acquisition.device_profile)
        if problem is not None:
            typer.echo(problem)
            raise typer.Exit(code=2)
    code = _run_plan(
        settings,
        plan_obj,
        output_dir=output_dir,
        db_url=db_url,
        simulate=simulate,
        pid_file=pid_file or settings.control.pid_file,
    )
    if code:
        raise typer.Exit(code=code)
