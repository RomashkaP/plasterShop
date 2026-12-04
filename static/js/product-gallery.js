"use strict";

const gallery = document.querySelector("[data-product-gallery]");

if (gallery) {
    const opener = gallery.querySelector("[data-gallery-open]");
    const main = gallery.querySelector("[data-gallery-main]");
    const dialog = gallery.querySelector("[data-gallery-dialog]");
    const preview = gallery.querySelector("[data-gallery-preview]");
    const viewport = gallery.querySelector("[data-gallery-viewport]");
    const zoom = gallery.querySelector("[data-gallery-zoom]");
    const close = gallery.querySelector("[data-gallery-close]");

    if (opener && main && preview && viewport && zoom && close && typeof dialog?.showModal === "function") {
        let selected = gallery.querySelector("[aria-current]");

        function isPlainClick(event) {
            return event.button === 0 && !event.ctrlKey && !event.metaKey && !event.altKey && !event.shiftKey;
        }

        for (const photo of gallery.querySelectorAll("[data-gallery-photo]")) {
            photo.addEventListener("click", event => {
                if (!isPlainClick(event)) return;

                event.preventDefault();
                if (photo === selected) return;

                selected?.removeAttribute("aria-current");
                photo.setAttribute("aria-current", "true");
                selected = photo;
                opener.href = photo.href;
                main.src = photo.href;
                main.alt = photo.dataset.photoAlt;
            });
        }

        opener.addEventListener("click", event => {
            if (!isPlainClick(event)) return;

            event.preventDefault();
            preview.src = opener.href;
            preview.alt = main.alt;
            dialog.showModal();
        });

        zoom.addEventListener("click", () => {
            const enlarged = zoom.getAttribute("aria-pressed") !== "true";
            zoom.setAttribute("aria-pressed", String(enlarged));
            viewport.classList.toggle("is-enlarged", enlarged);
            viewport.scrollLeft = (viewport.scrollWidth - viewport.clientWidth) / 2;
            viewport.scrollTop = (viewport.scrollHeight - viewport.clientHeight) / 2;
        });

        close.addEventListener("click", () => dialog.close());

        dialog.addEventListener("click", event => {
            if (event.target !== dialog) return;

            const bounds = dialog.getBoundingClientRect();
            if (event.clientX < bounds.left || event.clientX > bounds.right ||
                event.clientY < bounds.top || event.clientY > bounds.bottom) {
                dialog.close();
            }
        });

        dialog.addEventListener("close", () => {
            zoom.setAttribute("aria-pressed", "false");
            viewport.classList.remove("is-enlarged");
            opener.focus({ preventScroll: true });
        });
    }
}
