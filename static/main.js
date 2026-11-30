// Small enhancements without inline scripts (blocked by the Content-Security-Policy)
document.addEventListener('DOMContentLoaded', function () {
    // select the whole input on focus (party key, search)
    document.querySelectorAll('[data-select-on-focus]').forEach(function (input) {
        input.addEventListener('focus', function () {
            input.select();
        });
    });

    // copy buttons (redirect URI, generated passwords)
    document.querySelectorAll('[data-copy]').forEach(function (button) {
        button.addEventListener('click', function () {
            var label = button.textContent;
            var done = function () {
                button.textContent = 'Kopiert';
                setTimeout(function () { button.textContent = label; }, 1500);
            };
            // navigator.clipboard only exists on https and 127.0.0.1, fall back to the old way
            var fallback = function () {
                var input = button.parentElement.querySelector('input');
                if (input) {
                    input.select();
                    if (document.execCommand('copy')) { done(); }
                }
            };
            if (navigator.clipboard) {
                navigator.clipboard.writeText(button.getAttribute('data-copy')).then(done, fallback);
            } else {
                fallback();
            }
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
