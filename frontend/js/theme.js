(function () {
    const root = document.documentElement;
    const savedTheme = localStorage.getItem("invoiceiq-theme");

    function getPreferredTheme() {
        if (savedTheme === "dark" || savedTheme === "light") {
            return savedTheme;
        }

        return window.matchMedia &&
            window.matchMedia("(prefers-color-scheme: dark)").matches
            ? "dark"
            : "light";
    }

    function applyTheme(theme) {
        root.setAttribute("data-theme", theme);
        localStorage.setItem("invoiceiq-theme", theme);

        document.querySelectorAll("[data-theme-toggle]").forEach(function (button) {
            const label = theme === "dark" ? "Switch to light mode" : "Switch to dark mode";
            button.textContent = theme === "dark" ? "☀ Light" : "☾ Dark";
            button.setAttribute("aria-label", label);
            button.setAttribute("title", label);
        });
    }

    applyTheme(getPreferredTheme());

    document.addEventListener("DOMContentLoaded", function () {
        applyTheme(root.getAttribute("data-theme") || getPreferredTheme());

        document.querySelectorAll("[data-theme-toggle]").forEach(function (button) {
            button.addEventListener("click", function () {
                const current = root.getAttribute("data-theme");
                applyTheme(current === "dark" ? "light" : "dark");
            });
        });
    });
    window.getInvoiceIQSessionId = function () {
        const key = "invoiceiq-session-id";
        let sessionId = localStorage.getItem(key);
        if (!sessionId) {
            if (window.crypto && typeof window.crypto.randomUUID === "function") {
                sessionId = window.crypto.randomUUID();
            } else {
                sessionId = "sess-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 10);
            }
            localStorage.setItem(key, sessionId);
        }
        return sessionId;
    };
})();
