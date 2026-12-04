(() => {
    let generatedId = 0;
    const components = [];

    function enhanceSelect(select) {
        if (select.dataset.customSelectEnhanced) return;
        select.dataset.customSelectEnhanced = "true";
        if (!select.id) select.id = `custom-select-${++generatedId}`;

        const label = Array.from(select.labels || [])
            .map((item) => {
                const labelCopy = item.cloneNode(true);
                labelCopy.querySelectorAll("select").forEach((child) => child.remove());
                return labelCopy.textContent.trim();
            })
            .filter(Boolean)
            .join(" ");
        const accessibleName =
            select.getAttribute("aria-label") ||
            label ||
            select.title ||
            "Select an option";
        const wrapper = document.createElement("div");
        wrapper.className = "custom-select";
        select.classList.forEach((name) => {
            wrapper.classList.add(`custom-select--${name}`);
        });

        const trigger = document.createElement("button");
        trigger.type = "button";
        trigger.className = "custom-select-trigger";
        trigger.setAttribute("aria-haspopup", "listbox");
        trigger.setAttribute("aria-expanded", "false");
        trigger.setAttribute("aria-label", accessibleName);

        const selectedText = document.createElement("span");
        selectedText.className = "custom-select-value";
        const arrow = document.createElement("span");
        arrow.className = "custom-select-arrow";
        arrow.setAttribute("aria-hidden", "true");
        trigger.append(selectedText, arrow);

        const menu = document.createElement("div");
        menu.id = `${select.id}-options`;
        menu.className = "custom-select-menu";
        menu.hidden = true;
        const optionList = document.createElement("div");
        optionList.id = `${select.id}-listbox`;
        optionList.className = "custom-select-options";
        optionList.setAttribute("role", "listbox");
        optionList.setAttribute("aria-label", accessibleName);
        trigger.setAttribute("aria-controls", optionList.id);

        const searchInput = select.classList.contains("task-mapping-select")
            ? document.createElement("input")
            : null;
        const emptyState = document.createElement("p");
        emptyState.className = "custom-select-empty";
        emptyState.textContent = "No matching task types";
        emptyState.hidden = true;
        if (searchInput) {
            menu.classList.add("custom-select-menu-searchable");
            searchInput.type = "search";
            searchInput.className = "custom-select-search";
            searchInput.placeholder = "Search task types";
            searchInput.setAttribute("aria-label", "Search task types");
            searchInput.setAttribute("aria-controls", optionList.id);
            menu.append(searchInput);
        }
        menu.append(optionList, emptyState);
        wrapper.append(trigger, menu);

        select.classList.add("native-select-hidden");
        select.setAttribute("aria-hidden", "true");
        select.tabIndex = -1;
        select.insertAdjacentElement("afterend", wrapper);

        const optionButtons = [];

        function updateSelection() {
            const selectedOption = select.selectedOptions[0];
            const text = selectedOption?.textContent.trim() || "Select an option";
            selectedText.textContent = text;
            trigger.disabled = select.disabled;
            trigger.setAttribute("aria-label", `${accessibleName}: ${text}`);
            optionButtons.forEach((button, index) => {
                button.setAttribute(
                    "aria-selected",
                    select.options[index].selected ? "true" : "false"
                );
            });
        }

        function filterOptions() {
            if (!searchInput) return;
            const query = searchInput.value.trim().toLocaleLowerCase();
            let visibleOptions = 0;
            optionButtons.forEach((button, index) => {
                const matches = select.options[index].textContent
                    .trim()
                    .toLocaleLowerCase()
                    .includes(query);
                button.hidden = select.options[index].hidden || !matches;
                if (!button.hidden) visibleOptions += 1;
            });
            emptyState.hidden = visibleOptions > 0;
        }

        function renderOptions() {
            optionList.replaceChildren();
            optionButtons.length = 0;
            Array.from(select.options).forEach((option, index) => {
                const button = document.createElement("button");
                button.type = "button";
                button.className = "custom-select-option";
                button.setAttribute("role", "option");
                button.setAttribute("aria-selected", option.selected ? "true" : "false");
                button.tabIndex = -1;
                button.disabled = option.disabled || select.disabled;
                button.hidden = option.hidden;
                button.textContent = option.textContent.trim();
                button.addEventListener("click", () => {
                    if (button.disabled || button.hidden) return;
                    const previousIndex = select.selectedIndex;
                    select.selectedIndex = index;
                    updateSelection();
                    close(true);
                    if (index !== previousIndex) {
                        select.dispatchEvent(new Event("change", {bubbles: true}));
                    }
                });
                button.addEventListener("keydown", (event) => {
                    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
                        event.preventDefault();
                        focusOption(index + (event.key === "ArrowDown" ? 1 : -1));
                    } else if (event.key === "Home") {
                        event.preventDefault();
                        focusOption(0, 1);
                    } else if (event.key === "End") {
                        event.preventDefault();
                        focusOption(select.options.length - 1, -1);
                    }
                });
                optionButtons.push(button);
                optionList.append(button);
            });
            updateSelection();
            filterOptions();
        }

        function focusOption(start, direction = 1) {
            for (let offset = 0; offset < optionButtons.length; offset += 1) {
                const index =
                    (start + direction * offset + optionButtons.length) %
                    optionButtons.length;
                const button = optionButtons[index];
                if (!button.disabled && !button.hidden) {
                    button.focus();
                    return;
                }
            }
        }

        function open() {
            if (select.disabled) return;
            components.forEach((component) => {
                if (component !== api) component.close(false);
            });
            menu.hidden = false;
            wrapper.classList.add("is-open");
            trigger.setAttribute("aria-expanded", "true");
            if (searchInput) {
                searchInput.value = "";
                filterOptions();
                searchInput.focus();
                return;
            }
            const selectedIndex = select.selectedIndex;
            if (
                selectedIndex >= 0 &&
                optionButtons[selectedIndex] &&
                !optionButtons[selectedIndex].disabled &&
                !optionButtons[selectedIndex].hidden
            ) {
                optionButtons[selectedIndex].focus();
            } else {
                focusOption(0);
            }
        }

        function close(restoreFocus) {
            menu.hidden = true;
            wrapper.classList.remove("is-open");
            trigger.setAttribute("aria-expanded", "false");
            if (restoreFocus) trigger.focus();
        }

        const observer = new MutationObserver(renderOptions);
        const api = {
            wrapper,
            trigger,
            close,
            get isOpen() { return !menu.hidden; },
            dispose() {
                observer.disconnect();
                const index = components.indexOf(api);
                if (index >= 0) components.splice(index, 1);
            },
        };
        components.push(api);

        trigger.addEventListener("click", () => {
            if (menu.hidden) open();
            else close(false);
        });
        trigger.addEventListener("keydown", (event) => {
            if (event.key === "ArrowDown" || event.key === "ArrowUp") {
                event.preventDefault();
                open();
            }
        });
        if (searchInput) {
            searchInput.addEventListener("input", filterOptions);
            searchInput.addEventListener("keydown", (event) => {
                if (event.key === "ArrowDown") {
                    event.preventDefault();
                    focusOption(0);
                } else if (event.key === "ArrowUp") {
                    event.preventDefault();
                    focusOption(optionButtons.length - 1, -1);
                } else if (event.key === "Enter" && searchInput.value.trim()) {
                    const firstMatch = optionButtons.find(
                        (button) => !button.hidden && !button.disabled
                    );
                    if (firstMatch) {
                        event.preventDefault();
                        firstMatch.click();
                    }
                }
            });
        }
        wrapper.addEventListener("focusout", (event) => {
            if (!wrapper.contains(event.relatedTarget)) close(false);
        });
        select.addEventListener("invalid", (event) => {
            event.preventDefault();
            open();
        });
        select.addEventListener("change", updateSelection);
        select.form?.addEventListener("reset", () => {
            window.setTimeout(updateSelection, 0);
        });
        observer.observe(select, {
            attributes: true,
            attributeFilter: ["disabled", "hidden"],
            childList: true,
            subtree: true,
        });
        renderOptions();
    }

    function initCustomSelects(root = document) {
        root.querySelectorAll("select").forEach(enhanceSelect);
    }

    function disposeCustomSelects(root) {
        components
            .filter((component) => root.contains(component.wrapper))
            .forEach((component) => component.dispose());
    }

    window.initCustomSelects = initCustomSelects;
    window.disposeCustomSelects = disposeCustomSelects;
    initCustomSelects(document);

    document.addEventListener("click", (event) => {
        components.forEach((component) => {
            if (component.isOpen && !component.wrapper.contains(event.target)) {
                component.close(false);
            }
        });
    });

    document.addEventListener(
        "keydown",
        (event) => {
            if (event.key !== "Escape") return;
            const openComponents = components.filter((component) => component.isOpen);
            if (!openComponents.length) return;
            event.preventDefault();
            event.stopPropagation();
            openComponents[openComponents.length - 1].close(true);
        },
        true
    );
})();
