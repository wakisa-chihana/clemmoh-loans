// AJAX login handler for the login page
(function () {
    'use strict';

    function getCookie(name) {
        let cookieValue = null;
        if (document.cookie && document.cookie !== '') {
            const cookies = document.cookie.split(';');
            for (let i = 0; i < cookies.length; i++) {
                const cookie = cookies[i].trim();
                if (cookie.substring(0, name.length + 1) === (name + '=')) {
                    cookieValue = decodeURIComponent(cookie.substring(name.length + 1));
                    break;
                }
            }
        }
        return cookieValue;
    }

    const form = document.getElementById('login-form');
    if (!form) return;

    form.addEventListener('submit', function (e) {
        e.preventDefault();

        const data = new FormData(form);

        fetch(form.action, {
            method: 'POST',
            headers: {
                'X-CSRFToken': getCookie('csrftoken'),
                'Accept': 'application/json'
            },
            body: data,
            credentials: 'same-origin'
        }).then(function (res) {
            return res.json().then(function (json) {
                return {status: res.status, json: json};
            });
        }).then(function (resp) {
            // find error box in the page if present
            var $errorBox = document.getElementById('login-error');
            var $errorMsg = $errorBox ? $errorBox.querySelector('.login-error-message') : null;

            if (resp.status >= 200 && resp.status < 300 && resp.json.success) {
                if ($errorBox) { $errorBox.style.display = 'none'; $errorBox.setAttribute('aria-hidden', 'true'); }
                window.location.href = resp.json.redirect || '/dashboard';
                return;
            }

            // Determine error text — support string or object
            var err = 'Login failed';
            if (resp.json) {
                if (typeof resp.json.errors === 'string') err = resp.json.errors;
                else if (typeof resp.json.errors === 'object') {
                    // join object errors
                    var parts = [];
                    for (var k in resp.json.errors) if (resp.json.errors.hasOwnProperty(k)) {
                        var v = resp.json.errors[k];
                        if (Array.isArray(v)) parts.push(v.join(' '));
                        else parts.push(String(v));
                    }
                    if (parts.length) err = parts.join(' ');
                }
            }

            if ($errorBox && $errorMsg) {
                $errorBox.style.display = 'block';
                $errorBox.setAttribute('aria-hidden', 'false');
                $errorMsg.textContent = err;
            } else {
                alert(err);
            }
        }).catch(function (err) {
            console.error('Login error', err);
            var $errorBox = document.getElementById('login-error');
            var $errorMsg = $errorBox ? $errorBox.querySelector('.login-error-message') : null;
            if ($errorBox && $errorMsg) {
                $errorBox.style.display = 'block';
                $errorBox.setAttribute('aria-hidden', 'false');
                $errorMsg.textContent = 'An error occurred during login. Please try again.';
            } else {
                alert('An error occurred during login. Please try again.');
            }
        });
    });

})();
