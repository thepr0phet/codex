(() => {
    const overlay = document.querySelector("#app-confirmation");
    const title = document.querySelector("#app-confirmation-title");
    const message = document.querySelector("#app-confirmation-message");
    const cancelButton = overlay.querySelector("[data-confirm-cancel]");
    const acceptButton = overlay.querySelector("[data-confirm-accept]");
    let pendingForm;
    let pendingSubmitter;
    let returnFocusTarget;

    function closeConfirmation() {
        overlay.hidden = true;
        returnFocusTarget?.focus();
        pendingForm = null;
        pendingSubmitter = null;
        returnFocusTarget = null;
    }

    function openConfirmation(button) {
        pendingForm = button.form;
        pendingSubmitter = button;
        returnFocusTarget = button;
        title.textContent = button.dataset.confirmTitle || "Are you sure?";
        message.textContent = button.dataset.confirmMessage;
        acceptButton.textContent = button.dataset.confirmLabel || "Continue";
        acceptButton.classList.toggle("danger-button", button.dataset.confirmDanger !== "false");
        overlay.hidden = false;
        cancelButton.focus();
    }

    document.addEventListener("click", (event) => {
        const target = event.target instanceof Element
            ? event.target.closest("[data-confirm-message]")
            : null;
        if (!(target instanceof HTMLButtonElement) || !target.form) return;
        event.preventDefault();
        openConfirmation(target);
    });

    cancelButton.addEventListener("click", closeConfirmation);
    acceptButton.addEventListener("click", () => {
        const form = pendingForm;
        const submitter = pendingSubmitter;
        closeConfirmation();
        if (form?.isConnected) form.requestSubmit(submitter);
    });
    overlay.addEventListener("click", (event) => {
        if (event.target === overlay) closeConfirmation();
    });
    document.addEventListener("keydown", (event) => {
        if (overlay.hidden) return;
        if (event.key === "Escape") {
            event.preventDefault();
            closeConfirmation();
            return;
        }
        if (event.key !== "Tab") return;
        const focusableButtons = [cancelButton, acceptButton];
        const firstButton = focusableButtons[0];
        const lastButton = focusableButtons[focusableButtons.length - 1];
        if (event.shiftKey && document.activeElement === firstButton) {
            event.preventDefault();
            lastButton.focus();
        } else if (!event.shiftKey && document.activeElement === lastButton) {
            event.preventDefault();
            firstButton.focus();
        }
    });
})();
