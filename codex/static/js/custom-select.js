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
            selectedText.style.fontFamily = selectedOption?.dataset.fontStack || "";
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
                button.style.fontFamily = option.dataset.fontStack || "";
                button.setAttribute("role", "option");
                button.setAttribute("aria-selected", option.selected ? "true" : "false");
                button.tabIndex = -1;
                button.disabled = option.disabled || select.disabled;
                button.hidden = option.hidden;
                const label = document.createElement("span");
                label.className = "custom-select-option-label";
                label.textContent = option.textContent.trim();
                label.style.fontFamily = option.dataset.fontStack || "";
                button.append(label);
                if (option.dataset.palette) {
                    const palette = JSON.parse(option.dataset.palette);
                    const swatches = document.createElement("span");
                    swatches.className = "custom-select-option-palette";
                    swatches.setAttribute("aria-hidden", "true");
                    for (const key of [
                        "background",
                        "surface",
                        "primary",
                        "accent",
                        "nav",
                        "text",
                    ]) {
                        const color = palette[key];
                        if (typeof color !== "string" || !/^#[\da-f]{6}$/i.test(color)) continue;
                        const swatch = document.createElement("span");
                        swatch.className = "custom-select-option-swatch";
                        swatch.style.backgroundColor = color;
                        swatch.title = `${key}: ${color}`;
                        swatches.append(swatch);
                    }
                    if (swatches.childElementCount) {
                        button.classList.add("custom-select-option-with-palette");
                        button.append(swatches);
                    }
                }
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

        function positionMenu() {
            if (menu.hidden) return;
            const triggerRect = trigger.getBoundingClientRect();
            const viewport = window.visualViewport;
            const pageLeft = window.scrollX;
            const pageTop = window.scrollY;
            const layoutWidth =
                document.documentElement.clientWidth || window.innerWidth;
            const layoutHeight =
                document.documentElement.clientHeight || window.innerHeight;
            const viewportWidth = Math.min(
                viewport?.width || layoutWidth,
                layoutWidth
            );
            const viewportHeight = Math.min(
                viewport?.height || layoutHeight,
                layoutHeight
            );
            const viewportLeft = pageLeft + (viewport?.offsetLeft || 0);
            const viewportTop = pageTop + (viewport?.offsetTop || 0);
            const triggerLeft = triggerRect.left + pageLeft;
            const triggerTop = triggerRect.top + pageTop;
            const margin = 8;
            const gap = 4;
            const maxWidth = Math.max(0, viewportWidth - margin * 2);

            menu.style.position = "absolute";
            menu.style.left = "0";
            menu.style.right = "auto";
            menu.style.top = "0";
            menu.style.bottom = "auto";
            menu.style.minWidth = "0";
            menu.style.maxWidth = `${maxWidth}px`;
            menu.style.maxHeight = `${Math.max(0, viewportHeight - margin * 2)}px`;
            menu.style.width = "auto";

            const naturalWidth = Math.max(
                menu.scrollWidth,
                menu.getBoundingClientRect().width
            );
            const width = Math.min(
                Math.max(triggerRect.width, naturalWidth, 180),
                maxWidth
            );
            let left = Math.max(
                viewportLeft + margin,
                Math.min(
                    triggerLeft,
                    viewportLeft + viewportWidth - margin - width
                )
            );
            menu.style.width = `${width}px`;
            menu.style.left = `${left}px`;
            const placedRect = menu.getBoundingClientRect();
            const visibleLeft = viewportLeft - pageLeft;
            if (placedRect.left < visibleLeft + margin) {
                left += visibleLeft + margin - placedRect.left;
            } else if (
                placedRect.right > visibleLeft + viewportWidth - margin
            ) {
                left -=
                    placedRect.right -
                    (visibleLeft + viewportWidth - margin);
            }
            menu.style.left = `${left}px`;

            const desiredHeight = Math.min(menu.scrollHeight, 260);
            const spaceBelow = Math.max(
                0,
                viewportTop +
                    viewportHeight -
                    (triggerRect.bottom + pageTop) -
                    gap -
                    margin
            );
            const spaceAbove = Math.max(
                0,
                triggerTop - viewportTop - gap - margin
            );
            const openAbove =
                spaceBelow < desiredHeight && spaceAbove > spaceBelow;
            const availableHeight = openAbove ? spaceAbove : spaceBelow;
            menu.style.maxHeight = `${Math.min(260, availableHeight)}px`;

            const menuHeight = Math.min(
                menu.getBoundingClientRect().height,
                availableHeight
            );
            let top = openAbove
                ? triggerTop - gap - menuHeight
                : triggerRect.bottom + pageTop + gap;
            top = Math.max(
                viewportTop + margin,
                Math.min(
                    top,
                    viewportTop + viewportHeight - menuHeight - margin
                )
            );
            menu.style.top = `${top}px`;
            const placedMenuRect = menu.getBoundingClientRect();
            const visibleTop = viewportTop - pageTop;
            if (placedMenuRect.top < visibleTop + margin) {
                top += visibleTop + margin - placedMenuRect.top;
            } else if (
                placedMenuRect.bottom > visibleTop + viewportHeight - margin
            ) {
                top -=
                    placedMenuRect.bottom - (visibleTop + viewportHeight - margin);
            }
            menu.style.top = `${top}px`;
        }

        function open() {
            if (select.disabled) return;
            components.forEach((component) => {
                if (component !== api) component.close(false);
            });
            menu.hidden = false;
            document.body.append(menu);
            positionMenu();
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
            wrapper.append(menu);
            menu.removeAttribute("style");
            wrapper.classList.remove("is-open");
            trigger.setAttribute("aria-expanded", "false");
            if (restoreFocus) trigger.focus();
        }

        const observer = new MutationObserver(() => {
            renderOptions();
            positionMenu();
        });
        const api = {
            wrapper,
            trigger,
            close,
            positionMenu,
            contains(target) {
                return wrapper.contains(target) || menu.contains(target);
            },
            get isOpen() { return !menu.hidden; },
            dispose() {
                close(false);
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
            if (
                !wrapper.contains(event.relatedTarget) &&
                !menu.contains(event.relatedTarget)
            ) {
                close(false);
            }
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

    function repositionOpenMenus(event) {
        if (
            event.target instanceof Node &&
            components.some(
                (component) =>
                    component.isOpen && component.contains(event.target)
            )
        ) {
            return;
        }
        components.forEach((component) => {
            if (component.isOpen) component.positionMenu();
        });
    }

    window.addEventListener("resize", repositionOpenMenus);
    window.addEventListener("scroll", repositionOpenMenus, true);
    window.visualViewport?.addEventListener("resize", repositionOpenMenus);
    window.visualViewport?.addEventListener("scroll", repositionOpenMenus);

    document.addEventListener("click", (event) => {
        components.forEach((component) => {
            if (component.isOpen && !component.contains(event.target)) {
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
