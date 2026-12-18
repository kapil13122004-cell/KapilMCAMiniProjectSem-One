(() => {
    const pollIntervalMs = 3000;
    let requestInFlight = false;

    const getTargetSelector = () => {
        if (document.querySelector(".account-main-card")) {
            return ".account-main-card";
        }
        if (document.querySelector(".dashboard-tab-body")) {
            return ".dashboard-tab-body";
        }
        if (document.querySelector(".first-problem-content")) {
            return ".first-problem-content";
        }
        return "";
    };

    const shouldPause = () => {
        if (document.visibilityState === "hidden" || document.querySelector("dialog[open]")) {
            return true;
        }

        const url = new URL(window.location.href);
        if (
            url.searchParams.has("action_form")
            || url.searchParams.has("edit")
            || url.searchParams.get("new") === "1"
        ) {
            return true;
        }

        const activeElement = document.activeElement;
        if (
            activeElement
            && (
                activeElement.matches("input, textarea, select")
                || activeElement.closest("form")
            )
        ) {
            return true;
        }

        const hasSearch = Array.from(
            document.querySelectorAll(".banner-search input, .section-search input")
        ).some((input) => input.value.trim());
        if (hasSearch || (
            Array.from(
                document.querySelectorAll(
                    ".admin-filter-sidebar [data-admin-filter-button][aria-pressed='true']"
                )
            ).some((button) => button.dataset.adminFilterValue !== "all")
        )) {
            return true;
        }

        return false;
    };

    const contentSignature = (element) => element.textContent.replace(/\s+/g, " ").trim();

    const syncDashboardContent = async () => {
        if (requestInFlight || shouldPause()) {
            return;
        }

        const targetSelector = getTargetSelector();
        const currentTarget = targetSelector
            ? document.querySelector(targetSelector)
            : null;
        if (!currentTarget) {
            return;
        }

        const requestUrl = window.location.href;
        requestInFlight = true;
        try {
            const response = await fetch(requestUrl, {
                cache: "no-store",
                credentials: "same-origin",
                headers: { Accept: "text/html" },
            });
            if (response.redirected && new URL(response.url).pathname === "/login") {
                window.location.assign(response.url);
                return;
            }
            if (!response.ok) {
                throw new Error(`Dashboard sync returned HTTP ${response.status}`);
            }

            const responseText = await response.text();
            const nextDocument = new DOMParser().parseFromString(
                responseText,
                "text/html"
            );
            const nextTarget = nextDocument.querySelector(targetSelector);
            if (!nextTarget) {
                throw new Error(`Dashboard response is missing ${targetSelector}.`);
            }
            if (
                shouldPause()
                || window.location.href !== requestUrl
                || !currentTarget.isConnected
                || document.querySelector(targetSelector) !== currentTarget
            ) {
                return;
            }
            if (contentSignature(currentTarget) === contentSignature(nextTarget)) {
                return;
            }

            const scrollX = window.scrollX;
            const scrollY = window.scrollY;
            const listScrollPositions = Array.from(
                currentTarget.querySelectorAll(".admin-data-list"),
                (list) => ({ scrollTop: list.scrollTop, scrollLeft: list.scrollLeft })
            );
            currentTarget.replaceWith(nextTarget);
            window.scrollTo(scrollX, scrollY);
            nextTarget.querySelectorAll(".admin-data-list").forEach((list, index) => {
                const savedPosition = listScrollPositions[index];
                if (savedPosition) {
                    list.scrollTop = savedPosition.scrollTop;
                    list.scrollLeft = savedPosition.scrollLeft;
                }
            });
            document.dispatchEvent(
                new CustomEvent("dashboard-live-updated", {
                    detail: { targetSelector },
                })
            );
        } catch (error) {
            console.error("Unable to sync dashboard content.", error);
        } finally {
            requestInFlight = false;
        }
    };

    window.setInterval(syncDashboardContent, pollIntervalMs);
    document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "visible") {
            syncDashboardContent();
        }
    });
})();
