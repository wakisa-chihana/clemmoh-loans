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

        // Toggle submit button spinner (supports existing CSS .loading)
        var submitBtn = form.querySelector('button[type=submit]');
        // Find error elements once so helpers can access them
        var $errorBox = document.getElementById('login-error');
        var $errorMsg = $errorBox ? $errorBox.querySelector('.login-error-message') : null;
        function startSpinner() {
            if (submitBtn) { submitBtn.classList.add('loading'); submitBtn.disabled = true; }
        }
        function stopSpinner() {
            if (submitBtn) { submitBtn.classList.remove('loading'); submitBtn.disabled = false; }
        }

        // Local error auto-hide timer (2 seconds)
        var localErrorTimer = null;
        function hideLocalError() {
            if (localErrorTimer) { clearTimeout(localErrorTimer); localErrorTimer = null; }
            if ($errorBox) { $errorBox.style.display = 'none'; $errorBox.setAttribute('aria-hidden', 'true'); }
            if ($errorMsg) { $errorMsg.textContent = ''; }
        }
        function showLocalError(msg) {
            if ($errorBox && $errorMsg) {
                $errorBox.style.display = 'block';
                $errorBox.setAttribute('aria-hidden', 'false');
                $errorMsg.textContent = msg;
            } else {
                alert(msg);
            }
            // ensure spinner is stopped
            stopSpinner();
            // reset timer and auto-hide after 2s
            if (localErrorTimer) clearTimeout(localErrorTimer);
            localErrorTimer = setTimeout(hideLocalError, 2000);
        }

        startSpinner();

        fetch(form.action, {
            method: 'POST',
            headers: {
                'X-CSRFToken': getCookie('csrftoken'),
                'Accept': 'application/json',
                'X-Requested-With': 'XMLHttpRequest'
            },
            body: data,
            credentials: 'same-origin'
        }).then(function (res) {
            // Defensive handling: don't assume the response will be JSON.
            // If the server returns an HTML error page (eg. a 403/500 or redirect page),
            // res.json() will throw a SyntaxError (Unexpected token '<').
            // First check the content type header and only parse JSON if appropriate.
            var contentType = (res.headers && res.headers.get) ? res.headers.get('content-type') || '' : '';
            if (contentType.indexOf('application/json') !== -1) {
                return res.json().then(function (json) {
                    return {status: res.status, json: json};
                }).catch(function (parseErr) {
                    // Parsing error despite header set; fallback to text
                    return res.text().then(function (txt) {
                        return {status: res.status, text: txt};
                    });
                });
            }
            // Not JSON: fallback to text body so the caller can handle and display an informative message
            return res.text().then(function (txt) {
                return {status: res.status, text: txt};
            });
        }).then(function (resp) {
            // error box/message elements are available in outer scope

            if (resp.status >= 200 && resp.status < 300 && resp.json && resp.json.success) {
                if ($errorBox) { $errorBox.style.display = 'none'; $errorBox.setAttribute('aria-hidden', 'true'); }
                stopSpinner();
                
                // Check if 2FA is required
                if (resp.json.requires_2fa) {
                    // Show 2FA modal
                    $('#twoFactorModal').modal('show');
                    // Focus the input
                    document.getElementById('verification_code').focus();
                    return;
                }
                
                // Show a Bootstrap toast indicating redirecting, then redirect when it hides
                try {
                    // ensure toast container exists
                    var toastContainer = document.getElementById('login-toast-container');
                    if (!toastContainer) {
                        toastContainer = document.createElement('div');
                        toastContainer.id = 'login-toast-container';
                        // center horizontally at the top
                        toastContainer.className = 'position-fixed p-3';
                        toastContainer.style.zIndex = 1080; // above most UI
                        toastContainer.style.left = '50%';
                        toastContainer.style.top = '12px';
                        toastContainer.style.transform = 'translateX(-50%)';
                        document.body.appendChild(toastContainer);
                    } else {
                        // if already exists, ensure it's centered
                        toastContainer.className = 'position-fixed p-3';
                        toastContainer.style.left = '50%';
                        toastContainer.style.top = '12px';
                        toastContainer.style.transform = 'translateX(-50%)';
                    }
                    // create toast element
                    var toastEl = document.createElement('div');
                    toastEl.className = 'toast align-items-center text-bg-primary border-0';
                    toastEl.setAttribute('role', 'alert');
                    toastEl.setAttribute('aria-live', 'assertive');
                    toastEl.setAttribute('aria-atomic', 'true');
                    toastEl.innerHTML = '<div class="d-flex"><div class="toast-body">Redirecting...</div><button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast" aria-label="Close"></button></div>';
                    toastContainer.appendChild(toastEl);
                    var bsToast = null;
                    if (window.bootstrap && typeof window.bootstrap.Toast === 'function') {
                        bsToast = new bootstrap.Toast(toastEl, {delay: 1200});
                        toastEl.addEventListener('hidden.bs.toast', function () {
                            // remove toast from DOM
                            toastEl.remove();
                            window.location.href = resp.json.redirect || '/dashboard';
                        });
                        bsToast.show();
                    } else {
                        // fallback: brief timeout then redirect
                        setTimeout(function () { window.location.href = resp.json.redirect || '/dashboard'; }, 800);
                    }
                } catch (e) {
                    // if toast creation fails, redirect immediately
                    window.location.href = resp.json.redirect || '/dashboard';
                }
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

            // Display the error and ensure spinner stops
            stopSpinner();
            // Display error and auto-hide after 2s
            showLocalError(err);
            return;
        }

        // If we got here it was a non-JSON response (most likely HTML). Log a descriptive error and show a generic message.
        if (resp.text) {
            // If text begins with DOCTYPE or <html, likely an HTML error page. Log a single-line preview.
            var preview = resp.text.slice(0, 300).replace(/\s+/g, ' ');
            console.error('Login error: non-JSON response from server (status=' + resp.status + ')', preview);
            showLocalError('An unexpected server response was received. Please try again.');
        }
        return;
        }).catch(function (err) {
            console.error('Login error', err);
            stopSpinner();
            // Use showLocalError when available; fall back to inline display
            var message = 'An error occurred during login. Please try again.';
            if (typeof showLocalError === 'function') {
                showLocalError(message);
            } else if ($errorBox && $errorMsg) {
                $errorBox.style.display = 'block';
                $errorBox.setAttribute('aria-hidden', 'false');
                $errorMsg.textContent = message;
                // ensure it auto-hides
                if (localErrorTimer) clearTimeout(localErrorTimer);
                localErrorTimer = setTimeout(hideLocalError, 2000);
            } else {
                alert(message);
            }
        });
    });

})();
