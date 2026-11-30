// Replaces the former inline onfocus="this.select()" handlers (blocked by the Content-Security-Policy)
document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('[data-select-on-focus]').forEach(function (input) {
        input.addEventListener('focus', function () {
            input.select();
        });
    });
});
