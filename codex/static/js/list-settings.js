(() => {
    const form = document.querySelector("[data-list-settings-form]");
    if (!form) return;

    const rules = form.querySelector("[data-filter-rules]");
    const template = form.querySelector("[data-filter-rule-template]");
    const addButton = form.querySelector("[data-add-filter]");
    if (!rules || !template || !addButton) return;

    const updateRule = (rule, index) => {
        const field = rule.querySelector(".filter-field-select");
        const textValue = rule.querySelector(".filter-text-value");
        const attributeValue = rule.querySelector(".filter-attribute-value");
        const valueGroups = {
            project_id: rule.querySelector(".filter-project-value"),
            assigned_user_id: rule.querySelector(".filter-assigned-user-value"),
            urgency: rule.querySelector(".filter-urgency-value"),
        };
        const activeGroup = valueGroups[field.value];
        const textInput = textValue.querySelector("input");
        const attributeInput = attributeValue.querySelector("input");
        const isAttribute = field.value === "attribute";

        textValue.hidden = Boolean(activeGroup);
        textInput.required = !activeGroup;
        attributeValue.hidden = !isAttribute;
        attributeInput.required = isAttribute;
        Object.entries(valueGroups).forEach(([key, group]) => {
            group.hidden = key !== field.value;
        });
        rule.querySelector("[data-filter-title]").textContent = `Filter ${index + 1}`;
    };

    const updateRules = () => {
        rules.querySelectorAll("[data-filter-rule]").forEach(updateRule);
        addButton.disabled = rules.querySelectorAll("[data-filter-rule]").length >= 20;
    };

    rules.addEventListener("change", (event) => {
        const rule = event.target.closest("[data-filter-rule]");
        if (rule && event.target.matches(".filter-field-select")) updateRules();
    });

    rules.addEventListener("click", (event) => {
        const removeButton = event.target.closest("[data-remove-filter]");
        if (!removeButton) return;
        removeButton.closest("[data-filter-rule]").remove();
        updateRules();
    });

    addButton.addEventListener("click", () => {
        if (rules.querySelectorAll("[data-filter-rule]").length >= 20) return;
        const rule = template.content.firstElementChild.cloneNode(true);
        rules.append(rule);
        window.initCustomSelects(rule);
        updateRules();
    });

    updateRules();
})();
