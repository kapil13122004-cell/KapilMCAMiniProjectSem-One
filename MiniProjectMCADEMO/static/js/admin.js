(() => {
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
        if (button && dialog) {
            button.addEventListener("click", (event) => {
                event.preventDefault();
                dialog.showModal();
                button.setAttribute("aria-expanded", "true");
            });
            dialog.addEventListener("close", () => {
                button.setAttribute("aria-expanded", "false");
            });
        }
        if (closeButton && dialog) {
            closeButton.addEventListener("click", () => {
                dialog.close();
            });
        }
    };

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
