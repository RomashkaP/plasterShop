(function () {
    "use strict";

    const toggle = document.querySelector("[data-drawer-open]");
    const drawer = document.getElementById("site-navigation");
    const fallback = document.querySelector("[data-navigation-fallback]");

    if (!toggle || typeof drawer?.showModal !== "function") {
        return;
    }

    const root = document.documentElement;
    let pressedOutside = false;

    toggle.addEventListener("click", function () {
        drawer.showModal();
        toggle.setAttribute("aria-expanded", "true");
        root.classList.add("fw-drawer-open");
    });

    drawer.addEventListener("pointerdown", function (event) {
        pressedOutside = event.target === drawer;
    });

    drawer.addEventListener("click", function (event) {
        if (event.target === drawer && pressedOutside) {
            drawer.close();
        }
        pressedOutside = false;
    });

    drawer.addEventListener("close", function () {
        toggle.setAttribute("aria-expanded", "false");
        root.classList.remove("fw-drawer-open");
        pressedOutside = false;
    });

    toggle.hidden = false;
    if (fallback) {
        fallback.hidden = true;
    }
})();
