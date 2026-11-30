// Small enhancements without inline scripts (blocked by the Content-Security-Policy)
document.addEventListener('DOMContentLoaded', function () {
    // select the whole input on focus (party key, search)
    document.querySelectorAll('[data-select-on-focus]').forEach(function (input) {
        input.addEventListener('focus', function () {
            input.select();
        });
    });

    // confirmation for destructive buttons
    document.querySelectorAll('[data-confirm]').forEach(function (button) {
        button.addEventListener('click', function (event) {
            if (!window.confirm(button.getAttribute('data-confirm'))) {
                event.preventDefault();
            }
        });
    });

    // buttons disabled by the double submit protection stay disabled when going back in the browser
    window.addEventListener('pageshow', function () {
        document.querySelectorAll('button[disabled]').forEach(function (button) { button.disabled = false; });
    });

    // prevent double submits (e.g. wishing the same song twice by tapping fast)
    document.querySelectorAll('form[method="post"]').forEach(function (form) {
        form.addEventListener('submit', function () {
            form.querySelectorAll('button[type="submit"]').forEach(function (button) {
                setTimeout(function () { button.disabled = true; }, 0);
            });
        });
    });
});
