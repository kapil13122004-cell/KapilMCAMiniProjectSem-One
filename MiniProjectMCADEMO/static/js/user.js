(() => {
    const syncNavLinks = (targetUrl) => {
        const nav = document.querySelector(".account-section-nav");
        if (!nav) {
            return;
        }
        const url = new URL(targetUrl, window.location.origin);
        const activeTab = url.searchParams.get("tab") || "problems";
        const requestedActionTab = url.searchParams.get("action_form");
        const activeActionTab = requestedActionTab === activeTab ? requestedActionTab : "";
        nav.querySelectorAll("a.dashboard-tab").forEach((link) => {
            const linkUrl = new URL(link.href, window.location.origin);
            const linkTab = linkUrl.searchParams.get("tab") || "problems";
            const isMatch = linkTab === activeTab && !activeActionTab;
            link.classList.toggle("active", isMatch);
            if (isMatch) {
                link.setAttribute("aria-current", "page");
            } else {
                link.removeAttribute("aria-current");
            }
        });
        nav.querySelectorAll(".user-action-nav-button").forEach((button) => {
            const isMatch = button.dataset.actionTab === activeActionTab;
            button.classList.toggle("active", isMatch);
            button.setAttribute("aria-pressed", String(isMatch));
        });
    };

    const syncProfileState = (nextDocument, targetUrl, updateProfileDisplay) => {
        const url = new URL(targetUrl, window.location.origin);
        const currentTab = url.searchParams.get("tab") || "problems";
        const currentDialog = document.querySelector("#user-profile-dialog");
        if (currentDialog) {
            const tabInput = currentDialog.querySelector('input[name="return_tab"]');
            if (tabInput) {
                tabInput.value = currentTab;
            }
        }
        if (!updateProfileDisplay) {
            return;
        }
        const currentName = document.querySelector(".admin-name");
        const nextName = nextDocument.querySelector(".admin-name");
        if (currentName && nextName) {
            currentName.textContent = nextName.textContent;
        }
        const currentContacts = document.querySelectorAll(".profile-contact .contact-item > span");
        const nextContacts = nextDocument.querySelectorAll(".profile-contact .contact-item > span");
        currentContacts.forEach((node, index) => {
            if (nextContacts[index]) {
                node.textContent = nextContacts[index].textContent;
            }
        });
        const nextDialog = nextDocument.querySelector("#user-profile-dialog");
        if (currentDialog && nextDialog) {
            if (currentDialog.open) {
                currentDialog.close();
            }
            currentDialog.replaceWith(nextDialog);
        }
    };

    const showNoticePrompt = (message) => {
        const text = String(message || "").trim();
        if (!text) {
            return;
        }
        window.alert(text);
        const currentUrl = new URL(window.location.href);
        if (currentUrl.searchParams.has("notice")) {
            currentUrl.searchParams.delete("notice");
            window.history.replaceState(
                {},
                "",
                `${currentUrl.pathname}${currentUrl.search}${currentUrl.hash}`
            );
        }
    };

    const updateProblemCarousel = (carousel) => {
        const track = carousel.querySelector("[data-problem-carousel-track]");
        const viewport = carousel.querySelector(".user-problem-carousel-viewport");
        const allSlides = track ? Array.from(track.children) : [];
        const slides = allSlides.filter((slide) => !slide.hidden);
        if (!track || !viewport) {
            return;
        }

        const previousButton = carousel.querySelector("[data-problem-carousel-prev]");
        const nextButton = carousel.querySelector("[data-problem-carousel-next]");
        const itemLabel = carousel.dataset.itemLabel || "problems";
        if (!slides.length) {
            track.style.transform = "translateX(0)";
            if (previousButton) {
                previousButton.disabled = true;
            }
            if (nextButton) {
                nextButton.disabled = true;
            }
            allSlides.forEach((slide) => {
                slide.setAttribute("aria-hidden", "true");
                slide.inert = true;
            });
            carousel.setAttribute("aria-label", `No matching ${itemLabel}`);
            return;
        }

        const gap = Number.parseFloat(window.getComputedStyle(track).columnGap) || 0;
        const slideWidth = Math.max(...slides.map((slide) => slide.offsetWidth));
        const availableWidth = carousel.clientWidth;
        const requestedVisibleCount = Number.parseInt(carousel.dataset.visibleCount || "2", 10);
        const maximumVisibleCount = Math.max(
            1,
            Number.isNaN(requestedVisibleCount) ? 2 : requestedVisibleCount
        );
        const visibleCount = Math.min(
            maximumVisibleCount,
            Math.max(1, Math.floor((availableWidth + gap) / (slideWidth + gap)))
        );
        const viewportWidth = Math.min(
            availableWidth,
            slideWidth * visibleCount + gap * (visibleCount - 1)
        );
        viewport.style.width = `${viewportWidth}px`;
        const maxIndex = Math.max(0, slides.length - visibleCount);
        const requestedIndex = Number.parseInt(carousel.dataset.activeIndex || "0", 10);
        const currentIndex = Math.min(
            maxIndex,
            Math.max(0, Number.isNaN(requestedIndex) ? 0 : requestedIndex)
        );
        carousel.dataset.activeIndex = String(currentIndex);
        track.style.transform = `translateX(-${slides[currentIndex].offsetLeft}px)`;

        if (previousButton) {
            previousButton.disabled = currentIndex === 0;
        }
        if (nextButton) {
            nextButton.disabled = currentIndex === maxIndex;
        }

        const visibleSlides = new Set(slides.slice(currentIndex, currentIndex + visibleCount));
        allSlides.forEach((slide) => {
            const isVisible = visibleSlides.has(slide);
            slide.setAttribute("aria-hidden", String(!isVisible));
            slide.inert = !isVisible;
        });
        carousel.setAttribute(
            "aria-label",
            `Showing ${itemLabel} ${currentIndex + 1} to ${Math.min(currentIndex + visibleCount, slides.length)} of ${slides.length}`
        );
    };

    const initializeProblemCarousels = () => {
        document.querySelectorAll("[data-problem-carousel]").forEach((carousel) => {
            const previousButton = carousel.querySelector("[data-problem-carousel-prev]");
            const nextButton = carousel.querySelector("[data-problem-carousel-next]");
            carousel.dataset.activeIndex = "0";

            previousButton?.addEventListener("click", () => {
                carousel.dataset.activeIndex = String(
                    Number.parseInt(carousel.dataset.activeIndex, 10) - 1
                );
                updateProblemCarousel(carousel);
            });
            nextButton?.addEventListener("click", () => {
                carousel.dataset.activeIndex = String(
                    Number.parseInt(carousel.dataset.activeIndex, 10) + 1
                );
                updateProblemCarousel(carousel);
            });
            updateProblemCarousel(carousel);
        });
    };

    document.addEventListener("dashboard-search-updated", () => {
        document.querySelectorAll("[data-problem-carousel]").forEach(updateProblemCarousel);
    });

    window.addEventListener("resize", () => {
        document.querySelectorAll("[data-problem-carousel]").forEach(updateProblemCarousel);
    }, { passive: true });

    const findFormSubmitButton = (form) => {
        return Array.from(document.querySelectorAll("[data-form-submit-for]")).find(
            (button) => button.dataset.formSubmitFor === form.id
        ) || form.querySelector('button[type="submit"]');
    };

    const updateGlobalSearchState = () => {
        const searchInput = document.getElementById("global-user-search");
        const searchContainer = searchInput?.closest(".banner-search");
        const searchButton = searchContainer?.querySelector("button");
        if (!searchInput || !searchContainer || !searchButton) {
            return;
        }

        const url = new URL(window.location.href);
        const requestedTab = url.searchParams.get("tab") || "problems";
        const tabAliases = {
            overview: "problems",
            "show-problems": "upvotes",
            "show-bookings": "bookings",
            "show-equipment": "equipment",
        };
        const tab = tabAliases[requestedTab] || requestedTab;
        const isDataTab = ["problems", "bookings", "equipment", "upvotes"].includes(tab);
        const isActionForm = url.searchParams.get("action_form") === tab;
        const contactCard = document.getElementById("contact-us-card");
        const isEnabled = isDataTab && !isActionForm && (!contactCard || contactCard.hidden);

        if (!isEnabled && searchInput.value) {
            searchInput.value = "";
            searchInput.dispatchEvent(new Event("input", { bubbles: true }));
        }

        searchInput.disabled = !isEnabled;
        searchInput.setAttribute("aria-disabled", String(!isEnabled));
        searchInput.placeholder = isEnabled
            ? "What needs fixing?"
            : "Search works on the first four tabs";
        searchInput.title = isEnabled
            ? ""
            : "Search is available on the first four dashboard tabs.";
        searchButton.disabled = !isEnabled;
        searchButton.setAttribute("aria-disabled", String(!isEnabled));
        searchButton.title = isEnabled
            ? ""
            : "Search is available on the first four dashboard tabs.";
        searchContainer.classList.toggle("is-locked", !isEnabled);
    };

    const initializeDashboardControls = () => {
        const actionForm = document.getElementById("user-action-form-panel");
        const actionTab = document.querySelector(".admin-tab-content.user-action-form-tab");
        if (actionForm && actionTab) {
            const toggle = document.querySelector(
                `.submit-toggle-btn[data-target="user-action-submit"]`
            );
            const submit = document.getElementById("user-action-submit");
            const stepper = document.querySelector(
                `[data-form-stepper-for="${actionForm.id}"]`
            );
            const actionBody = actionTab.parentElement;
            if (stepper && actionBody && stepper.parentElement !== actionBody) {
                actionBody.appendChild(stepper);
            }
            [actionForm, toggle, submit].forEach((element) => {
                if (element && element.parentElement !== actionTab) {
                    actionTab.appendChild(element);
                }
            });
        }

        document.querySelectorAll("form.account-form[data-step-form]").forEach((form) => {
            if (form.dataset.stepsInitialized === "true") {
                return;
            }
            const steps = Array.from(form.querySelectorAll("[data-form-step]"));
            const stepper = document.querySelector(
                `[data-form-stepper-for="${form.id}"]`
            );
            const indicators = stepper
                ? Array.from(stepper.querySelectorAll("[data-step]"))
                : [];
            if (steps.length < 2 || indicators.length < steps.length) {
                return;
            }

            let currentStep = Math.max(
                0,
                steps.findIndex((step) => step.classList.contains("active"))
            );
            const validateStep = (stepIndex) => {
                const controls = steps[stepIndex].querySelectorAll("input, select, textarea");
                const invalidControl = Array.from(controls).find(
                    (control) => !control.disabled && control.willValidate && !control.validity.valid
                );
                if (invalidControl) {
                    invalidControl.reportValidity();
                    return false;
                }
                return true;
            };
            const setStep = (stepIndex) => {
                currentStep = stepIndex;
                steps.forEach((step, index) => {
                    step.classList.toggle("active", index === currentStep);
                });
                indicators.forEach((indicator) => {
                    const index = Number(indicator.dataset.step) - 1;
                    indicator.classList.toggle("active", index === currentStep);
                    if (index === currentStep) {
                        indicator.setAttribute("aria-current", "step");
                    } else {
                        indicator.removeAttribute("aria-current");
                    }
                });
            };

            indicators.forEach((indicator) => {
                indicator.addEventListener("click", () => {
                    const targetStep = Number(indicator.dataset.step) - 1;
                    if (indicator.disabled || targetStep < 0 || targetStep >= steps.length) {
                        return;
                    }
                    for (let stepIndex = 0; stepIndex < targetStep; stepIndex += 1) {
                        if (!validateStep(stepIndex)) {
                            setStep(stepIndex);
                            return;
                        }
                    }
                    setStep(targetStep);
                });
            });
            form.addEventListener("submit", (event) => {
                const isMobile = window.matchMedia("(max-width: 572px)").matches;
                if (isMobile) {
                    for (let stepIndex = 0; stepIndex < steps.length; stepIndex += 1) {
                        if (!validateStep(stepIndex)) {
                            event.preventDefault();
                            event.stopPropagation();
                            return;
                        }
                    }
                    return;
                }
                if (currentStep < steps.length - 1) {
                    if (!validateStep(currentStep)) {
                        event.preventDefault();
                        event.stopPropagation();
                        return;
                    }
                    event.preventDefault();
                    event.stopPropagation();
                    setStep(currentStep + 1);
                    return;
                }
                for (let stepIndex = 0; stepIndex < steps.length; stepIndex += 1) {
                    if (!validateStep(stepIndex)) {
                        event.preventDefault();
                        event.stopPropagation();
                        setStep(stepIndex);
                        return;
                    }
                }
            });
            form.dataset.stepsInitialized = "true";
            setStep(currentStep);
        });

        document.querySelectorAll(".submit-toggle-btn").forEach((toggle) => {
            if (toggle.dataset.toggleInitialized === "true") {
                return;
            }
            toggle.addEventListener("click", () => {
                const submit = document.getElementById(toggle.dataset.target);
                if (!submit) {
                    return;
                }
                const isOpen = !submit.classList.contains("visible");
                submit.classList.toggle("visible", isOpen);
                toggle.classList.toggle("open", isOpen);
                toggle.setAttribute("aria-expanded", String(isOpen));
            });
            toggle.dataset.toggleInitialized = "true";
        });

        const dialogButton = document.getElementById("open-user-action-dialog");
        const actionDialog = document.getElementById("user-action-dialog");
        const closeDialogButton = document.getElementById("close-user-action-dialog");
        if (dialogButton && actionDialog) {
            dialogButton.addEventListener("click", () => {
                actionDialog.showModal();
                dialogButton.setAttribute("aria-expanded", "true");
            });
            actionDialog.addEventListener("close", () => {
                dialogButton.setAttribute("aria-expanded", "false");
            });
        }
        if (closeDialogButton && actionDialog) {
            closeDialogButton.addEventListener("click", () => {
                actionDialog.close();
            });
        }

        const bookingForm = document.querySelector(
            'form.account-form input[name="action"][value="book-space"]'
        )?.form;
        if (bookingForm) {
            const categorySelect = bookingForm.querySelector("#booking-category");
            const roomSelect = bookingForm.querySelector("#booking-room");
            const roomNameInput = bookingForm.querySelector("#booking-room-name");
            const arrivalSelect = bookingForm.querySelector("#booking-arrival-time");
            const departureInput = bookingForm.querySelector("#booking-departure-time");
            const submitBtn = findFormSubmitButton(bookingForm);
            const nextStepButton = document.querySelector(
                `[data-form-stepper-for="${bookingForm.id}"] .problem-step-tab[data-step="2"]`
            );
            const roomData = JSON.parse(
                document.querySelector("#booking-room-data")?.textContent || "[]"
            );

            const syncRoomOptions = (keepCurrentRoom) => {
                const category = categorySelect.value;
                const matching = roomData.filter((r) => r.category === category);
                const previousId = keepCurrentRoom ? roomSelect.value : "";
                roomSelect.replaceChildren();
                if (!matching.length) {
                    const opt = document.createElement("option");
                    opt.value = "";
                    opt.textContent = "No rooms";
                    opt.disabled = true;
                    opt.selected = true;
                    roomSelect.appendChild(opt);
                    roomSelect.disabled = true;
                    roomNameInput.value = "";
                    submitBtn.disabled = true;
                    nextStepButton.disabled = true;
                    if (!keepCurrentRoom) {
                        window.alert(`No rooms are listed for ${category}.`);
                    }
                    return;
                }
                roomSelect.disabled = false;
                submitBtn.disabled = false;
                nextStepButton.disabled = false;
                matching.forEach((room) => {
                    const opt = document.createElement("option");
                    opt.value = room.id;
                    opt.textContent = room.room_number;
                    opt.dataset.name = room.name;
                    roomSelect.appendChild(opt);
                });
                const picked = matching.find((r) => r.id === previousId) || matching[0];
                roomSelect.value = picked.id;
                roomNameInput.value = picked.name;
            };

            categorySelect.addEventListener("change", () => syncRoomOptions(false));
            roomSelect.addEventListener("change", () => {
                const selected = roomData.find((r) => r.id === roomSelect.value);
                roomNameInput.value = selected ? selected.name : "";
            });
            const syncDeparture = () => {
                const opt = arrivalSelect.selectedOptions[0];
                departureInput.value = opt?.dataset.departure || "";
            };
            arrivalSelect.addEventListener("change", syncDeparture);
            syncRoomOptions(true);
            syncDeparture();
        }

        const equipmentForm = document.querySelector(
            'form.account-form input[name="action"][value="request-equipment"]'
        )?.form;
        if (equipmentForm) {
            const categorySelect = equipmentForm.querySelector("#equipment-category");
            const itemSelect = equipmentForm.querySelector("#equipment-item");
            const dateInput = equipmentForm.querySelector("#equipment-date");
            const arrivalSelect = equipmentForm.querySelector("#equipment-arrival-time");
            const departureInput = equipmentForm.querySelector("#equipment-departure-time");
            const submitButton = findFormSubmitButton(equipmentForm);
            const nextStepButton = document.querySelector(
                `[data-form-stepper-for="${equipmentForm.id}"] .problem-step-tab[data-step="2"]`
            );
            const itemData = JSON.parse(
                document.querySelector("#equipment-item-data")?.textContent || "[]"
            );
            let requestNumber = 0;
            let lastUnavailableKey = "";

            const setAvailabilityState = (message, isUnavailable) => {
                if (!itemSelect.value || itemSelect.disabled) {
                    submitButton.disabled = true;
                    submitButton.dataset.noItems = "true";
                    delete submitButton.dataset.unavailableMessage;
                    return;
                }
                delete submitButton.dataset.noItems;
                submitButton.disabled = false;
                if (isUnavailable) {
                    submitButton.dataset.unavailableMessage = `${message} Please choose another item or time.`;
                } else {
                    delete submitButton.dataset.unavailableMessage;
                }
            };

            const updateDeparture = () => {
                const opt = arrivalSelect.selectedOptions[0];
                departureInput.value = opt?.dataset.departure || "";
            };

            const updateAvailability = async (announceIfUnavailable) => {
                const requestId = ++requestNumber;
                updateDeparture();
                if (!itemSelect.value || itemSelect.disabled || !dateInput.value || !arrivalSelect.value) {
                    setAvailabilityState(
                        itemSelect.disabled ? `No items are listed for ${categorySelect.value}.` : "",
                        itemSelect.disabled
                    );
                    return;
                }
                const departure = arrivalSelect.selectedOptions[0]?.dataset.departure || "";
                const key = `${itemSelect.value}|${dateInput.value}|${arrivalSelect.value}`;
                try {
                    const params = new URLSearchParams({
                        equipment_id: itemSelect.value,
                        date: dateInput.value,
                        return_date: dateInput.value,
                        arrival_time: arrivalSelect.value,
                        departure_time: departure,
                    });
                    const response = await fetch(
                        `/user/equipment-availability?${params.toString()}`,
                        { credentials: "same-origin" }
                    );
                    const result = await response.json();
                    if (requestId !== requestNumber) {
                        return;
                    }
                    if (!response.ok) {
                        throw new Error(result.error || "Unable to check availability.");
                    }
                    setAvailabilityState(result.message, !result.available);
                    if (!result.available && announceIfUnavailable && lastUnavailableKey !== key) {
                        window.alert(`${result.message} Please choose another item or time.`);
                        lastUnavailableKey = key;
                    } else if (result.available) {
                        lastUnavailableKey = "";
                    }
                } catch (error) {
                    if (requestId !== requestNumber) {
                        return;
                    }
                    setAvailabilityState(error.message, true);
                    if (announceIfUnavailable) {
                        window.alert(error.message);
                    }
                }
            };

            const syncItemsForCategory = (keepSelected, announce) => {
                const category = categorySelect.value;
                const matching = itemData.filter((item) => item.category === category);
                const prev = keepSelected ? itemSelect.value : "";
                itemSelect.replaceChildren();
                if (!matching.length) {
                    const opt = document.createElement("option");
                    opt.value = "";
                    opt.textContent = "No items";
                    opt.disabled = true;
                    opt.selected = true;
                    itemSelect.appendChild(opt);
                    itemSelect.disabled = true;
                    nextStepButton.disabled = true;
                    updateAvailability(false);
                    if (!keepSelected) {
                        window.alert(`No items are listed for ${category}.`);
                    }
                    return;
                }
                itemSelect.disabled = false;
                nextStepButton.disabled = false;
                matching.forEach((item) => {
                    const opt = document.createElement("option");
                    opt.value = item.id;
                    opt.textContent = item.item_id && item.item_id !== "—"
                        ? `${item.name} (${item.item_id})`
                        : item.name;
                    itemSelect.appendChild(opt);
                });
                const picked = matching.find((i) => i.id === prev) || matching[0];
                itemSelect.value = picked.id;
                updateAvailability(announce);
            };

            categorySelect.addEventListener("change", () => syncItemsForCategory(false, true));
            itemSelect.addEventListener("change", () => updateAvailability(true));
            dateInput.addEventListener("change", () => updateAvailability(true));
            arrivalSelect.addEventListener("change", () => updateAvailability(true));
            syncItemsForCategory(true, false);
        }

        const noticeHost = document.querySelector("[data-dashboard-notice]");
        if (noticeHost) {
            const message = noticeHost.getAttribute("data-dashboard-notice");
            noticeHost.removeAttribute("data-dashboard-notice");
            showNoticePrompt(message);
        }
        initializeProblemCarousels();
        updateGlobalSearchState();
    };

    const renderDashboardResponse = async (response, options = {}) => {
        const responseUrl = new URL(response.url, window.location.href);
        if (responseUrl.pathname === "/login") {
            window.location.assign(responseUrl.href);
            return;
        }
        const responseText = await response.text();
        const nextDocument = new DOMParser().parseFromString(
            responseText,
            "text/html"
        );
        const nextMainCard = nextDocument.querySelector(".account-main-card");
        const currentMainCard = document.querySelector(".account-main-card");
        if (!response.ok || !nextMainCard || !currentMainCard) {
            const message = nextDocument.body.textContent.trim();
            window.alert(message || "The request could not be completed.");
            return;
        }

        currentMainCard.replaceWith(nextMainCard);
        syncNavLinks(responseUrl);
        syncProfileState(nextDocument, responseUrl, Boolean(options.syncProfile));
        document.title = nextDocument.title;
        if (options.pushHistory !== false) {
            window.history.pushState(
                {},
                "",
                `${responseUrl.pathname}${responseUrl.search}${responseUrl.hash}`
            );
        }
        initializeDashboardControls();
    };

    const navigateDashboard = async (url, options = {}) => {
        try {
            const response = await fetch(url, {
                method: options.method || "GET",
                headers: options.headers || {},
                body: options.body,
                credentials: "same-origin",
            });
            await renderDashboardResponse(response, options);
        } catch (error) {
            window.alert(`Unable to load the dashboard: ${error.message}`);
        }
    };

    const contactButton = document.getElementById("contact-us-button");
    const contactCard = document.getElementById("contact-us-card");
    const contactOkButton = document.getElementById("contact-us-ok");
    const dashboardPanel = document.querySelector(".dashboard-panel");

    const positionContactCard = () => {
        if (!contactButton || !contactCard || !dashboardPanel || contactCard.hidden) {
            return;
        }
        const panelRect = dashboardPanel.getBoundingClientRect();
        const btnRect = contactButton.getBoundingClientRect();
        const maxLeft = Math.max(12, panelRect.width - contactCard.offsetWidth - 16);
        const desiredLeft = Math.max(12, Math.min(btnRect.left - panelRect.left, maxLeft));
        contactCard.style.left = `${desiredLeft}px`;
        contactCard.style.top = `${btnRect.bottom - panelRect.top + 8}px`;
    };

    const closeContactCard = () => {
        if (contactCard && !contactCard.hidden) {
            contactCard.hidden = true;
        }
        if (contactButton) {
            contactButton.setAttribute("aria-expanded", "false");
        }
        updateGlobalSearchState();
    };

    if (
        contactButton
        && contactCard
        && contactButton.dataset.contactInitialized !== "true"
    ) {
        contactButton.addEventListener("click", () => {
            const willOpen = contactCard.hidden;
            contactCard.hidden = !willOpen;
            contactButton.setAttribute("aria-expanded", String(willOpen));
            updateGlobalSearchState();
            if (willOpen) {
                positionContactCard();
                contactOkButton?.focus();
            }
        });
        window.addEventListener("resize", positionContactCard);
        contactButton.dataset.contactInitialized = "true";
    }

    if (
        contactOkButton
        && contactOkButton.dataset.contactInitialized !== "true"
    ) {
        contactOkButton.addEventListener("click", () => {
            closeContactCard();
            contactButton?.focus();
        });
        contactOkButton.dataset.contactInitialized = "true";
    }

    document.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && contactCard && !contactCard.hidden) {
            closeContactCard();
            contactButton?.focus();
        }
    });

    document.addEventListener("click", (event) => {
        if (
            contactCard
            && !contactCard.hidden
            && !event.target.closest("#contact-us-card")
            && !event.target.closest("#contact-us-button")
        ) {
            closeContactCard();
        }
        if (event.target.closest("[data-profile-dialog-open]")) {
            document.querySelector("#user-profile-dialog")?.showModal();
            return;
        }
        if (event.target.closest("[data-profile-dialog-close]")) {
            document.querySelector("#user-profile-dialog")?.close();
            return;
        }
        const actionNavButton = event.target.closest(".user-action-nav-button");
        if (actionNavButton) {
            event.preventDefault();
            closeContactCard();
            const tab = actionNavButton.dataset.actionTab;
            navigateDashboard(
                `/user/dashboard?tab=${encodeURIComponent(tab)}&action_form=${encodeURIComponent(tab)}`
            );
            return;
        }
        const link = event.target.closest(".account-section-nav a.dashboard-tab");
        if (!link || link.origin !== window.location.origin) {
            return;
        }
        event.preventDefault();
        closeContactCard();
        navigateDashboard(link.href);
    });

    document.addEventListener("submit", (event) => {
        const form = event.target.closest(
            "form.account-form, form.account-upvote-form, form.account-cancel-form, form.user-profile-form"
        );
        if (!form) {
            return;
        }
        event.preventDefault();
        if (
            form.classList.contains("account-cancel-form")
            && !window.confirm("Cancel this room booking?")
        ) {
            return;
        }
        const submitButton = findFormSubmitButton(form);
        if (submitButton && submitButton.dataset.unavailableMessage) {
            window.alert(submitButton.dataset.unavailableMessage);
            return;
        }
        if (submitButton && submitButton.disabled) {
            window.alert("Please select an available item before submitting.");
            return;
        }
        if (submitButton) {
            submitButton.disabled = true;
        }
        const parentDialog = form.closest("dialog");
        if (parentDialog && parentDialog.open) {
            parentDialog.close();
        }
        const formAction = form.getAttribute("action") || "/user/action";
        const isProfileForm = form.classList.contains("user-profile-form");
        navigateDashboard(formAction, {
            method: "POST",
            headers: {
                "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
                "X-Requested-With": "XMLHttpRequest",
            },
            body: new URLSearchParams(new FormData(form)),
            syncProfile: isProfileForm,
        }).finally(() => {
            if (submitButton && submitButton.isConnected && !submitButton.dataset.noItems) {
                submitButton.disabled = false;
            }
        });
    });

    window.addEventListener("popstate", () => {
        navigateDashboard(window.location.href, { pushHistory: false });
    });
    document.addEventListener("dashboard-live-updated", initializeDashboardControls);
    initializeDashboardControls();
})();
