(() => {
    const pollIntervalMs = 2000;
    let requestInFlight = false;
    let stopped = false;

    const syncIssueStatuses = async () => {
        if (stopped || requestInFlight || document.visibilityState === "hidden") {
            return;
        }

        const cards = Array.from(document.querySelectorAll("[data-issue-id]"));
        const issueIds = Array.from(
            new Set(cards.map((card) => card.dataset.issueId).filter(Boolean))
        );
        if (!issueIds.length) {
            return;
        }

        const currentUrl = new URL(window.location.href);
        const tab = currentUrl.pathname === "/user/first-problem"
            ? "problems"
            : currentUrl.searchParams.get("tab") || "problems";
        requestInFlight = true;

        try {
            const statuses = {};
            for (let offset = 0; offset < issueIds.length; offset += 100) {
                const requestUrl = new URL(
                    "/api/problem-statuses",
                    window.location.origin
                );
                requestUrl.searchParams.set("tab", tab);
                requestUrl.searchParams.set(
                    "role",
                    currentUrl.pathname.startsWith("/admin/") ? "admin" : "user"
                );
                requestUrl.searchParams.set(
                    "ids",
                    issueIds.slice(offset, offset + 100).join(",")
                );
                const response = await fetch(requestUrl, {
                    cache: "no-store",
                    credentials: "same-origin",
                    headers: { Accept: "application/json" },
                });
                if (response.status === 401) {
                    stopped = true;
                    window.clearInterval(pollTimer);
                    return;
                }
                if (!response.ok) {
                    throw new Error(`Status sync returned HTTP ${response.status}`);
                }

                const payload = await response.json();
                Object.assign(statuses, payload.statuses);
            }

            let carouselChanged = false;
            cards.forEach((card) => {
                const status = statuses[card.dataset.issueId];
                if (typeof status !== "string") {
                    return;
                }

                const statusElement = card.querySelector("[data-issue-status]");
                if (statusElement && statusElement.textContent !== status) {
                    statusElement.textContent = status;
                }

                const isDone = status === "Work Done";
                const isPending = status === "Pending";
                const isProgress = !isDone && !isPending;
                const statusCard = card.querySelector(".first-problem-status-card");
                if (statusCard) {
                    statusCard.classList.toggle("is-done", isDone);
                    statusCard.classList.toggle("is-pending", isPending);
                    statusCard.classList.toggle("is-progress", isProgress);
                }

                const statusPill = card.querySelector(".status-pill");
                if (statusPill) {
                    statusPill.classList.toggle("status-done", isDone);
                    statusPill.classList.toggle("status-seen", status === "Seen");
                    statusPill.classList.toggle("status-solution", status === "Solution provided");
                    statusPill.classList.toggle("status-awaiting", status === "Awaiting confirmation");
                }

                const upvoteForm = card.querySelector(".first-problem-upvote-form");
                if (upvoteForm) {
                    upvoteForm.hidden = !isPending;
                }

                const upvoteSlide = card.closest(".user-upvotes-list .user-problem-slide");
                if (upvoteSlide && upvoteSlide.hidden !== isDone) {
                    upvoteSlide.hidden = isDone;
                    carouselChanged = true;
                }
            });

            if (carouselChanged) {
                document.dispatchEvent(new Event("dashboard-search-updated"));
            }
        } catch (error) {
            console.error("Unable to sync problem statuses.", error);
        } finally {
            requestInFlight = false;
        }
    };

    const pollTimer = window.setInterval(syncIssueStatuses, pollIntervalMs);
    document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "visible") {
            syncIssueStatuses();
        }
    });
    syncIssueStatuses();
})();
