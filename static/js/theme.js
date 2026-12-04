(function () {
    "use strict";

    const root = document.documentElement;
    const storageKey = "fairy-workshop-theme";
    let userTheme;

    try {
        const savedTheme = window.localStorage.getItem(storageKey);
        if (savedTheme === "light" || savedTheme === "dark") {
            userTheme = savedTheme;
        }
    } catch {
        // Storage can be blocked. The current page can still change themes.
    }

    const systemTheme = typeof window.matchMedia === "function"
        ? window.matchMedia("(prefers-color-scheme: dark)")
        : null;
    const buttons = [];

    function applyTheme(theme) {
        root.dataset.theme = theme;
        for (const button of buttons) {
            button.setAttribute("aria-pressed", String(button.dataset.themeOption === theme));
        }
    }

    function applySystemTheme() {
        if (!userTheme) {
            applyTheme(systemTheme?.matches ? "dark" : "light");
        }
    }

    if (userTheme) {
        applyTheme(userTheme);
    } else {
        applySystemTheme();
    }
    systemTheme?.addEventListener?.("change", applySystemTheme);

    document.addEventListener("DOMContentLoaded", function () {
        for (const controls of document.querySelectorAll("[data-theme-controls]")) {
            const light = controls.querySelector('button[data-theme-option="light"]');
            const dark = controls.querySelector('button[data-theme-option="dark"]');
            if (!light || !dark) {
                continue;
            }

            buttons.push(light, dark);
            for (const button of [light, dark]) {
                button.addEventListener("click", function () {
                    userTheme = button.dataset.themeOption;
                    applyTheme(userTheme);

                    try {
                        window.localStorage.setItem(storageKey, userTheme);
                    } catch {
                        // Keep the explicit choice for this page.
                    }
                });
            }
            applyTheme(root.dataset.theme);
            controls.hidden = false;
        }
    });
})();
