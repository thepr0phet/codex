(() => {
    function settingsContainerFor(form) {
        const settingsShell = form.closest(".settings-shell");
        if (settingsShell) {
            return {container: settingsShell, selector: ".settings-shell", kind: "settings"};
        }
        const settingsPage = form.closest("main[data-in-place-settings]");
        if (settingsPage) {
            const kind = settingsPage.dataset.inPlaceSettings;
            return {
                container: settingsPage,
                selector: `main[data-in-place-settings="${kind}"]`,
                kind,
            };
        }
        return null;
    }

    function showSaveError(form, message) {
        let notice = form.querySelector(".settings-request-error");
        if (!notice) {
            notice = document.createElement("p");
            notice.className = "notice error settings-request-error";
            notice.setAttribute("role", "alert");
            form.append(notice);
        }
        notice.textContent = message;
    }

    document.addEventListener("click", (event) => {
        if (!(event.target instanceof Element)) return;
        const form = event.target.closest(
            ".settings-shell form, main[data-in-place-settings] form"
        );
        const button = event.target.closest(
            'button:not([type]), button[type="submit"], input[type="submit"]'
        );
        if (form && button?.form === form && button.name) {
            form.dataset.submitterName = button.name;
            form.dataset.submitterValue = button.value;
        }
    });

    document.addEventListener("submit", async (event) => {
        const form = event.target;
        if (
            !(form instanceof HTMLFormElement) ||
            form.matches(".restore-form") ||
            form.dataset.submitting === "true"
        ) {
            return;
        }
        const scope = settingsContainerFor(form);
        if (!scope) return;

        event.preventDefault();
        form.dataset.submitting = "true";
        const submitButtons = [...form.querySelectorAll(
            'button:not([type]), button[type="submit"], input[type="submit"]'
        )];
        submitButtons.forEach((button) => {
            button.disabled = true;
        });

        try {
            const formData = new FormData(form);
            if (event.submitter?.name) {
                formData.append(event.submitter.name, event.submitter.value);
            } else if (form.dataset.submitterName) {
                formData.append(
                    form.dataset.submitterName,
                    form.dataset.submitterValue || ""
                );
            }
            delete form.dataset.submitterName;
            delete form.dataset.submitterValue;

            const response = await fetch(form.action, {
                method: "POST",
                body: formData,
            });
            const html = await response.text();
            const parsed = new DOMParser().parseFromString(html, "text/html");
            const serverError = parsed.querySelector(
                ".settings-main .notice.error, main[data-in-place-settings] .notice.error"
            );
            if (!response.ok || serverError) {
                throw new Error(
                    serverError?.textContent.trim() || `Save failed (${response.status}).`
                );
            }
            if (form.dataset.reloadAfterSave === "true") {
                window.location.assign(response.url);
                return;
            }

            const nextContainer = parsed.querySelector(scope.selector);
            if (!nextContainer) {
                window.location.assign(response.url);
                return;
            }

            const activeElement = document.activeElement;
            const activeId = activeElement?.id;
            const activeName = activeElement?.getAttribute("name");
            const scrollX = window.scrollX;
            const scrollY = window.scrollY;
            const currentNavigation = document.querySelector(".top-nav");
            const nextNavigation = parsed.querySelector(".top-nav");
            window.disposeCustomSelects?.(scope.container);
            if (currentNavigation && nextNavigation) {
                window.disposeCustomSelects?.(currentNavigation);
                currentNavigation.replaceWith(nextNavigation);
                window.initCustomSelects?.(nextNavigation);
            }
            scope.container.replaceWith(nextContainer);
            document.title = parsed.title;
            const nextUrl = new URL(response.url);
            window.history.replaceState(
                null,
                "",
                `${nextUrl.pathname}${nextUrl.search}${nextUrl.hash}`
            );
            window.initCustomSelects?.(nextContainer);
            if (scope.kind === "settings") {
                window.initializeSettingsInteractions?.(nextContainer);
            } else if (scope.kind === "list") {
                window.initializeListSettingsInteractions?.(nextContainer);
            }
            const focusTarget = [...nextContainer.querySelectorAll(
                "input, select, textarea, button"
            )].find((control) =>
                (activeId && control.id === activeId) ||
                (activeName && control.getAttribute("name") === activeName)
            );
            focusTarget?.focus();
            window.scrollTo(scrollX, scrollY);
        } catch (error) {
            showSaveError(form, error.message || "Could not save these settings.");
            submitButtons.forEach((button) => {
                button.disabled = false;
            });
        } finally {
            form.dataset.submitting = "false";
        }
    });
})();
