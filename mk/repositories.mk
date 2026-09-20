# =============================================================================
#  mk/repositories.mk — clones dos repositórios Peralex
# =============================================================================

GITHUB_ORG := https://github.com/Peralex
REPO_NAMES := mlib_devel casperfpga skarab_yb_docs

.PHONY: repositories

repositories: ## Clona (se necessário) os repositórios Peralex em repositories/
	@mkdir -p "$(REPOS_DIR)"
	@for repo in $(REPO_NAMES); do \
		dest="$(REPOS_DIR)/$$repo"; \
		if [ -d "$$dest/.git" ]; then \
			printf '  \033[32m[ok]\033[0m %-16s já clonado\n' "$$repo"; \
		else \
			printf '  \033[36m[>>]\033[0m %-16s clonando...\n' "$$repo"; \
			git clone -q "$(GITHUB_ORG)/$$repo.git" "$$dest" || exit 1; \
		fi; \
	done
