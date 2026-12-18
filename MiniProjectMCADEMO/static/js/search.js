(() => {
    const filterSection = (searchInput) => {
        const section = searchInput.closest(".admin-tab-content")
            || document.querySelector(".dashboard-tab-body .admin-tab-content");
        const dataList = section && section.querySelector(".admin-data-list");
        if (!dataList) {
            return;
        }

        const query = searchInput.value.trim().toLocaleLowerCase();
        const selectedFilters = new Map(
            Array.from(
                section.querySelectorAll(
                    "[data-admin-filter-button][aria-pressed='true']"
                ),
                (button) => [
                    button.dataset.adminFilterGroup,
                    button.dataset.adminFilterValue,
                ]
            )
        );
        const carousel = dataList.querySelector("[data-problem-carousel]");
        const track = carousel && carousel.querySelector("[data-problem-carousel-track]");
        const rows = track
            ? Array.from(track.children)
            : Array.from(dataList.querySelectorAll(".admin-data-row"));
        let visibleRows = 0;
        rows.forEach((row) => {
            const matchesSearch = row.textContent.toLocaleLowerCase().includes(query);
            const matchesFilters = Array.from(selectedFilters).every(
                ([group, value]) => value === "all"
                    || row.dataset[`filter${group[0].toUpperCase()}${group.slice(1)}`] === value
            );
            const matches = matchesSearch && matchesFilters;
            row.hidden = !matches;
            if (matches) {
                visibleRows += 1;
            }
        });

        let emptyMessage = dataList.querySelector(".search-empty-state");
        if (!emptyMessage) {
            emptyMessage = document.createElement("p");
            emptyMessage.className = "search-empty-state";
            emptyMessage.textContent = "No matching records found.";
            dataList.appendChild(emptyMessage);
        }
        emptyMessage.hidden = visibleRows !== 0;
        if (carousel) {
            carousel.hidden = visibleRows === 0;
            carousel.dataset.activeIndex = "0";
            document.dispatchEvent(new Event("dashboard-search-updated"));
        }
    };

    document.addEventListener("input", (event) => {
        const searchInput = event.target.closest(".section-search input[type='search'], .banner-search input[type='search']");
        if (searchInput) {
            filterSection(searchInput);
        }
    });

    document.addEventListener("click", (event) => {
        const filterButton = event.target.closest("[data-admin-filter-button]");
        if (filterButton) {
            const filterGroup = filterButton.closest(".admin-filter-options");
            if (filterGroup) {
                filterGroup.querySelectorAll("[data-admin-filter-button]").forEach(
                    (button) => {
                        button.setAttribute(
                            "aria-pressed",
                            String(button === filterButton)
                        );
                    }
                );
            }
            const searchInput = document.querySelector(
                ".banner-search input[type='search']"
            );
            if (searchInput) {
                filterSection(searchInput);
            }
            return;
        }

        const searchButton = event.target.closest(".section-search button, .banner-search button");
        if (!searchButton) {
            return;
        }
        const searchContainer = searchButton.closest(".section-search, .banner-search");
        const searchInput = searchContainer && searchContainer.querySelector("input[type='search']");
        if (searchInput) {
            filterSection(searchInput);
        }
    });

    document.addEventListener("keydown", (event) => {
        if (event.key !== "Enter") {
            return;
        }
        const searchInput = event.target.closest(".section-search input[type='search'], .banner-search input[type='search']");
        if (searchInput) {
            event.preventDefault();
            filterSection(searchInput);
        }
    });
})();
