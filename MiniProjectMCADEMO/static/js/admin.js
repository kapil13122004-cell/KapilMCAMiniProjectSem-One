(() => {
    document.addEventListener("toggle", (event) => {
        const editor = event.target;
        if (
            !(editor instanceof HTMLDetailsElement)
            || !editor.matches(".admin-progress-editor")
            || !editor.open
        ) {
            return;
        }

        const problemCard = editor.closest(".admin-problem-row");
        if (!problemCard) {
            return;
        }

        problemCard.querySelectorAll(".admin-progress-editor[open]").forEach(
            (openEditor) => {
                if (openEditor !== editor) {
                    openEditor.open = false;
                }
            }
        );
    }, true);

    const currentHistoryState = window.history.state;
    const dashboardHistoryState = currentHistoryState
        && typeof currentHistoryState === "object"
        ? currentHistoryState
        : {};
    window.history.replaceState(
        { ...dashboardHistoryState, adminDashboard: true },
        "",
        window.location.href
    );

    const getDashboardContext = (url) => {
        const tab = url.searchParams.get("tab") || "problems";
        const requestedProblemOrder = url.searchParams.get("problem_order");
        return {
            pathname: url.pathname,
            tab,
            problemOrder: tab === "problems"
                ? requestedProblemOrder === "upvotes" ? "upvotes" : "new"
                : "",
        };
    };

    const readDashboardState = () => ({
        context: getDashboardContext(new URL(window.location.href)),
        pageX: window.scrollX,
        pageY: window.scrollY,
        dataLists: Array.from(
            document.querySelectorAll(".dashboard-tab-body .admin-data-list"),
            (list) => ({ scrollTop: list.scrollTop, scrollLeft: list.scrollLeft })
        ),
        searches: Array.from(
            document.querySelectorAll(".banner-search input[type='search']"),
            (input) => input.value
        ),
        filterButtons: Array.from(
            document.querySelectorAll(
                ".admin-filter-sidebar [data-admin-filter-button][aria-pressed='true']"
            ),
            (button) => ({
                group: button.dataset.adminFilterGroup,
                value: button.dataset.adminFilterValue,
            })
        ),
    });

    const restoreDashboardState = (state, target, targetUrl) => {
        const nextContext = getDashboardContext(targetUrl);
        const sameSection = nextContext.pathname === state.context.pathname
            && nextContext.tab === state.context.tab;
        const sameContext = sameSection
            && nextContext.problemOrder === state.context.problemOrder;
        if (sameSection) {
            target.querySelectorAll("[data-admin-filter-button]").forEach(
                (button) => {
                    const selected = state.filterButtons.some(
                        (filter) => filter.group === button.dataset.adminFilterGroup
                            && filter.value === button.dataset.adminFilterValue
                    );
                    button.setAttribute("aria-pressed", String(selected));
                }
            );
            const searchInputs = document.querySelectorAll(
                ".banner-search input[type='search']"
            );
            state.searches.forEach((value, index) => {
                if (searchInputs[index]) {
                    searchInputs[index].value = value;
                    searchInputs[index].dispatchEvent(new Event("input", { bubbles: true }));
                }
            });
        }

        requestAnimationFrame(() => {
            window.scrollTo(state.pageX, state.pageY);
            if (sameContext) {
                target.querySelectorAll(".admin-data-list").forEach((list, index) => {
                    const savedList = state.dataLists[index];
                    if (savedList) {
                        list.scrollTop = savedList.scrollTop;
                        list.scrollLeft = savedList.scrollLeft;
                    }
                });
            }
        });
    };

    const syncDashboardTabs = (targetUrl) => {
        const activeTab = targetUrl.searchParams.get("tab") || "problems";
        document.querySelectorAll(".dashboard-tabs a.dashboard-tab").forEach((link) => {
            const linkTab = new URL(link.href, window.location.origin)
                .searchParams.get("tab") || "problems";
            const isActive = linkTab === activeTab;
            link.classList.toggle("active", isActive);
            if (isActive) {
                link.setAttribute("aria-current", "page");
            } else {
                link.removeAttribute("aria-current");
            }
        });
    };

    let dashboardNavigationInFlight = false;
    const loadDashboardContent = async (targetUrl, addHistoryEntry = false) => {
        if (dashboardNavigationInFlight) {
            return;
        }

        dashboardNavigationInFlight = true;
        const state = readDashboardState();
        try {
            const response = await fetch(targetUrl.href, {
                cache: "no-store",
                credentials: "same-origin",
                headers: { Accept: "text/html" },
            });
            const responseUrl = new URL(response.url, targetUrl);
            if (response.redirected && responseUrl.pathname === "/login") {
                window.location.assign(responseUrl.href);
                return;
            }
            if (!response.ok) {
                throw new Error(`Dashboard navigation returned HTTP ${response.status}`);
            }

            const responseText = await response.text();
            const nextDocument = new DOMParser().parseFromString(
                responseText,
                "text/html"
            );
            const nextTarget = nextDocument.querySelector(".dashboard-tab-body");
            const currentTarget = document.querySelector(".dashboard-tab-body");
            if (!nextTarget || !currentTarget) {
                throw new Error("Dashboard response is missing dashboard content.");
            }

            const noticeHost = nextTarget.querySelector("[data-dashboard-notice]");
            const noticeMessage = noticeHost
                ? noticeHost.getAttribute("data-dashboard-notice")
                : "";
            currentTarget.replaceWith(nextTarget);
            if (addHistoryEntry) {
                window.history.pushState(
                    { adminDashboard: true, adminEdit: true },
                    "",
                    responseUrl.href
                );
            }
            syncDashboardTabs(responseUrl);
            restoreDashboardState(state, nextTarget, responseUrl);
            document.dispatchEvent(
                new CustomEvent("dashboard-live-updated", {
                    detail: { targetSelector: ".dashboard-tab-body" },
                })
            );

            const resourceDialogId = nextTarget.getAttribute(
                "data-open-resource-dialog"
            );
            if (resourceDialogId) {
                const resourceDialog = document.getElementById(resourceDialogId);
                if (resourceDialog && !resourceDialog.open) {
                    resourceDialog.showModal();
                }
            }
            if (noticeMessage) {
                window.alert(noticeMessage);
            }
        } catch (error) {
            console.error("Unable to load dashboard content.", error);
            window.alert("Unable to open this record. Please try again.");
        } finally {
            dashboardNavigationInFlight = false;
        }
    };

    const syncAdminConfirmationToggle = (input) => {
        input.setAttribute("aria-checked", String(input.checked));
    };

    const submitAdminForm = async (event, form) => {
        const actionUrl = new URL(
            form.getAttribute("action") || window.location.href,
            window.location.href
        );
        const isProfileForm = actionUrl.pathname === "/admin/profile";
        if (
            event.defaultPrevented
            || form.method.toLowerCase() !== "post"
            || form.target
            || actionUrl.origin !== window.location.origin
            || (!isProfileForm && actionUrl.pathname !== "/admin/action")
        ) {
            return;
        }
        event.preventDefault();
        if (form.dataset.submitting === "true") {
            return;
        }

        form.dataset.submitting = "true";
        const confirmationToggle = form.querySelector(
            ".admin-confirmation-toggle"
        );
        const confirmationTogglePreviousState = confirmationToggle
            ? confirmationToggle.dataset.previousChecked
            : undefined;
        const submitter = event.submitter;
        const submitterWasDisabled = submitter instanceof HTMLButtonElement
            ? submitter.disabled
            : false;
        if (submitter instanceof HTMLButtonElement) {
            submitter.disabled = true;
        }
        const state = readDashboardState();
        const formData = new FormData(form);
        if (
            (submitter instanceof HTMLButtonElement || submitter instanceof HTMLInputElement)
            && submitter.name
        ) {
            formData.append(submitter.name, submitter.value);
        }

        try {
            const response = await fetch(actionUrl.href, {
                method: "POST",
                body: new URLSearchParams(formData),
                credentials: "same-origin",
                headers: { Accept: "text/html" },
            });
            const responseUrl = new URL(response.url, window.location.href);
            if (response.redirected && responseUrl.pathname === "/login") {
                window.location.assign(responseUrl.href);
                return;
            }

            const responseText = await response.text();
            const nextDocument = new DOMParser().parseFromString(
                responseText,
                "text/html"
            );
            const nextTarget = nextDocument.querySelector(".dashboard-tab-body");
            const currentTarget = document.querySelector(".dashboard-tab-body");
            if (!nextTarget || !currentTarget) {
                throw new Error(
                    `Admin form returned HTTP ${response.status} without dashboard content.`
                );
            }

            const noticeHost = nextTarget.querySelector("[data-dashboard-notice]");
            const noticeMessage = noticeHost
                ? noticeHost.getAttribute("data-dashboard-notice")
                : "";
            const profileMessage = nextTarget.getAttribute("data-profile-message") || "";
            if (!response.ok && !profileMessage) {
                throw new Error(`Admin form returned HTTP ${response.status}`);
            }

            const dashboardUrl = new URL(responseUrl);
            if (dashboardUrl.pathname !== "/admin/dashboard") {
                dashboardUrl.pathname = "/admin/dashboard";
                dashboardUrl.search = "";
            }
            if (isProfileForm && profileMessage) {
                const profileDialog = document.getElementById("profile-dialog");
                if (profileDialog && !profileDialog.open) {
                    profileDialog.showModal();
                }
            } else if (isProfileForm) {
                document.getElementById("profile-dialog")?.close();
                const currentName = document.querySelector(".admin-name");
                const nextName = nextDocument.querySelector(".admin-name");
                if (currentName && nextName) {
                    currentName.textContent = nextName.textContent;
                }
                const currentContacts = document.querySelectorAll(
                    ".profile-contact .contact-item > span"
                );
                const nextContacts = nextDocument.querySelectorAll(
                    ".profile-contact .contact-item > span"
                );
                currentContacts.forEach((contact, index) => {
                    if (nextContacts[index]) {
                        contact.textContent = nextContacts[index].textContent;
                    }
                });
            }

            currentTarget.replaceWith(nextTarget);

            const cleanUrl = new URL(dashboardUrl);
            cleanUrl.searchParams.delete("notice");
            window.history.replaceState(
                { adminDashboard: true },
                "",
                `${cleanUrl.pathname}${cleanUrl.search}${cleanUrl.hash}`
            );
            syncDashboardTabs(dashboardUrl);
            restoreDashboardState(state, nextTarget, dashboardUrl);
            document.dispatchEvent(
                new CustomEvent("dashboard-live-updated", {
                    detail: { targetSelector: ".dashboard-tab-body" },
                })
            );
            const message = profileMessage || noticeMessage;
            if (message) {
                window.alert(message);
            }
        } catch (error) {
            if (
                confirmationToggle
                && confirmationTogglePreviousState !== undefined
            ) {
                confirmationToggle.checked =
                    confirmationTogglePreviousState === "true";
                syncAdminConfirmationToggle(confirmationToggle);
            }
            console.error("Unable to submit admin form.", error);
            window.alert("Unable to complete this action. Please try again.");
        } finally {
            form.dataset.submitting = "false";
            if (confirmationToggle) {
                confirmationToggle.disabled = false;
                delete confirmationToggle.dataset.previousChecked;
            }
            if (submitter instanceof HTMLButtonElement) {
                submitter.disabled = submitterWasDisabled;
            }
        }
    };

    document.addEventListener("change", (event) => {
        const input = event.target;
        if (
            !(input instanceof HTMLInputElement)
            || !input.matches(".admin-confirmation-toggle")
        ) {
            return;
        }

        syncAdminConfirmationToggle(input);
        const form = input.closest("form");
        if (!form) {
            return;
        }

        input.dataset.previousChecked = String(!input.checked);
        input.disabled = true;
        if (typeof form.requestSubmit === "function") {
            form.requestSubmit();
        } else {
            form.submit();
        }
    });

    document.addEventListener("submit", (event) => {
        if (event.target instanceof HTMLFormElement) {
            submitAdminForm(event, event.target);
        }
    });

    document.addEventListener("click", (event) => {
        if (
            event.defaultPrevented
            || event.button !== 0
            || event.metaKey
            || event.ctrlKey
            || event.shiftKey
            || event.altKey
            || !(event.target instanceof Element)
        ) {
            return;
        }

        const link = event.target.closest("a.row-link");
        const problemSortLink = event.target.closest("a.problem-sort-button");
        if (problemSortLink) {
            const targetUrl = new URL(problemSortLink.href, window.location.href);
            if (
                targetUrl.origin === window.location.origin
                && targetUrl.pathname === "/admin/dashboard"
                && targetUrl.searchParams.get("tab") === "problems"
                && ["new", "upvotes"].includes(
                    targetUrl.searchParams.get("problem_order")
                )
            ) {
                event.preventDefault();
                if (
                    getDashboardContext(targetUrl).problemOrder
                    !== getDashboardContext(new URL(window.location.href)).problemOrder
                ) {
                    loadDashboardContent(targetUrl, true);
                }
            }
            return;
        }

        if (!link || link.target || link.hasAttribute("download")) {
            return;
        }
        const targetUrl = new URL(link.href, window.location.href);
        if (
            targetUrl.origin !== window.location.origin
            || targetUrl.pathname !== "/admin/dashboard"
            || !targetUrl.searchParams.has("edit")
            || !["college-spaces", "equipment"].includes(
                targetUrl.searchParams.get("tab")
            )
        ) {
            return;
        }

        event.preventDefault();
        loadDashboardContent(targetUrl, true);
    });

    window.addEventListener("popstate", (event) => {
        if (event.state && event.state.adminDashboard) {
            loadDashboardContent(new URL(window.location.href));
        }
    });

    const profileDialog = document.getElementById("profile-dialog");
    const editProfileBtn = document.getElementById("edit-profile");
    const closeProfileBtn = document.getElementById("close-profile");
    if (editProfileBtn && profileDialog) {
        editProfileBtn.addEventListener("click", () => {
            profileDialog.showModal();
        });
    }
    if (closeProfileBtn && profileDialog) {
        closeProfileBtn.addEventListener("click", () => {
            profileDialog.close();
        });
    }

    const bindResourceDialog = (buttonId, dialogId, closeButtonId) => {
        const button = document.getElementById(buttonId);
        const dialog = document.getElementById(dialogId);
        const closeButton = document.getElementById(closeButtonId);
        if (button && dialog && button.dataset.dialogInitialized !== "true") {
            button.addEventListener("click", (event) => {
                event.preventDefault();
                dialog.showModal();
                button.setAttribute("aria-expanded", "true");
            });
            dialog.addEventListener("close", () => {
                button.setAttribute("aria-expanded", "false");
                const currentUrl = new URL(window.location.href);
                if (!currentUrl.searchParams.has("edit")) {
                    return;
                }
                if (window.history.state && window.history.state.adminEdit) {
                    window.history.back();
                    return;
                }
                currentUrl.searchParams.delete("edit");
                window.history.replaceState(
                    { adminDashboard: true },
                    "",
                    `${currentUrl.pathname}${currentUrl.search}${currentUrl.hash}`
                );
            });
            button.dataset.dialogInitialized = "true";
        }
        if (
            closeButton
            && dialog
            && closeButton.dataset.dialogInitialized !== "true"
        ) {
            closeButton.addEventListener("click", () => {
                dialog.close();
            });
            closeButton.dataset.dialogInitialized = "true";
        }
    };

    const initializeResourceDialogs = () => {
        bindResourceDialog(
            "add-college-spaces-button",
            "college-spaces-dialog",
            "close-college-spaces-dialog"
        );
        bindResourceDialog(
            "add-equipment-button",
            "equipment-dialog",
            "close-equipment-dialog"
        );
    };
    initializeResourceDialogs();
    document.addEventListener("dashboard-live-updated", initializeResourceDialogs);

    const panelBody = document.querySelector(".dashboard-tab-body");
    const noticeHost = document.querySelector("[data-dashboard-notice]");
    const noticeMessage = noticeHost ? noticeHost.getAttribute("data-dashboard-notice") : "";
    const profileMessage = panelBody ? panelBody.getAttribute("data-profile-message") : "";
    const openProfile = panelBody && panelBody.getAttribute("data-open-profile-dialog") === "true";
    const openResourceId = panelBody ? panelBody.getAttribute("data-open-resource-dialog") : "";

    if (openProfile && profileDialog) {
        profileDialog.showModal();
    }
    if (openResourceId) {
        const resDialog = document.getElementById(openResourceId);
        if (resDialog) {
            resDialog.showModal();
        }
    }
    if (profileMessage) {
        window.alert(profileMessage);
    }
    if (noticeMessage) {
        window.alert(noticeMessage);
        const currentUrl = new URL(window.location.href);
        if (currentUrl.searchParams.has("notice")) {
            currentUrl.searchParams.delete("notice");
            window.history.replaceState(
                {},
                "",
                `${currentUrl.pathname}${currentUrl.search}${currentUrl.hash}`
            );
        }
    }
})();
