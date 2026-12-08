(() => {
    const switchers = Array.from(
        document.querySelectorAll(".profile-switcher")
    );
    if (switchers.length === 0) return;

    const margin = 8;
    const gap = 4;

    function positionMenu(switcher, summary, menu) {
        if (!switcher.open) return;
        if (menu.parentElement !== document.body) {
            menu.classList.add("is-profile-menu-portal");
            document.body.append(menu);
        }

        const summaryRect = summary.getBoundingClientRect();
        const viewportHeight =
            document.documentElement.clientHeight || window.innerHeight;
        const desiredHeight = Math.min(menu.scrollHeight, 420);
        const spaceBelow = Math.max(
            0,
            viewportHeight - summaryRect.bottom - gap - margin
        );
        const spaceAbove = Math.max(0, summaryRect.top - gap - margin);
        const openAbove =
            spaceBelow < desiredHeight && spaceAbove > spaceBelow;
        const availableHeight = openAbove ? spaceAbove : spaceBelow;
        menu.style.maxHeight = `${Math.min(420, availableHeight)}px`;

        const menuHeight = Math.min(
            menu.getBoundingClientRect().height,
            availableHeight
        );
        const top = openAbove
            ? summaryRect.top - gap - menuHeight
            : summaryRect.bottom + gap;
        menu.style.top = `${Math.max(
            margin,
            Math.min(top, viewportHeight - menuHeight - margin)
        )}px`;
    }

    switchers.forEach((switcher) => {
        const summary = switcher.querySelector("summary");
        const menu = switcher.querySelector(".profile-menu");
        if (!summary || !menu) return;

        function closeMenu() {
            switcher.open = false;
            summary.focus();
        }

        function restoreMenu() {
            switcher.append(menu);
            menu.classList.remove("is-profile-menu-portal");
            menu.style.removeProperty("top");
            menu.style.removeProperty("max-height");
        }

        switcher.addEventListener("toggle", () => {
            if (switcher.open) {
                switchers.forEach((other) => {
                    if (other !== switcher) other.open = false;
                });
                menu.classList.add("is-profile-menu-portal");
                document.body.append(menu);
                positionMenu(switcher, summary, menu);
            } else {
                restoreMenu();
            }
        });

        document.addEventListener("click", (event) => {
            if (
                switcher.open &&
                !switcher.contains(event.target) &&
                !menu.contains(event.target)
            ) {
                switcher.open = false;
            }
        });

        document.addEventListener("keydown", (event) => {
            if (switcher.open && event.key === "Escape") closeMenu();
        });

        const reposition = () => positionMenu(switcher, summary, menu);
        window.addEventListener("resize", reposition);
        window.addEventListener("scroll", reposition, true);
        window.visualViewport?.addEventListener("resize", reposition);
        window.visualViewport?.addEventListener("scroll", reposition);

        if (switcher.open) {
            menu.classList.add("is-profile-menu-portal");
            document.body.append(menu);
            positionMenu(switcher, summary, menu);
        }
    });
})();
