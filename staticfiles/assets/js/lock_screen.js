/**
 * Lock Screen JavaScript
 * Handles password verification, UI interactions, and accessibility features
 */

document.addEventListener('DOMContentLoaded', function() {
    const lockForm = document.getElementById('lockScreenForm');
    const passwordInput = document.getElementById('password');
    const togglePassword = document.getElementById('togglePassword');
    const submitBtn = lockForm.querySelector('button[type="submit"]');
    const btnText = submitBtn.querySelector('.btn-text');
    const spinner = submitBtn.querySelector('.spinner-border');

    // Check if in lockout mode
    const lockoutElement = document.getElementById('lockout-timer');
    if (lockoutElement) {
        const remaining = parseInt(lockoutElement.dataset.remaining);
        startLockoutTimer(remaining);
        return; // Don't initialize form handlers if locked out
    }

    // Form submission handler
    lockForm.addEventListener('submit', function(e) {
        e.preventDefault();

        const password = passwordInput.value.trim();
        if (!password) {
            showAlert('Please enter your password.', 'warning');
            passwordInput.focus();
            return;
        }

        const formData = new FormData(this);
        const csrfTokenField = document.querySelector('[name=csrfmiddlewaretoken]');
        const csrfToken = csrfTokenField ? csrfTokenField.value : '';

        // Show loading state AFTER building FormData so disabled inputs
        // (disabled by setLoadingState) are still included in the payload.
        setLoadingState(true);

        // Create AbortController for timeout
        const controller = new AbortController();
        const timeoutId = setTimeout(() => controller.abort(), 30000); // 30 second timeout for weak networks

        fetch(window.location.href, {
            method: 'POST',
            body: formData,
            credentials: 'same-origin',
            signal: controller.signal,
            headers: {
                'X-CSRFToken': csrfToken,
                'X-Requested-With': 'XMLHttpRequest'
            }
        })
        .then(async response => {
            clearTimeout(timeoutId);
            const contentType = response.headers.get('content-type') || '';

            if (!response.ok) {
                if (response.status === 429) {
                    // Rate limited
                    return response.json().then(data => {
                        if (data.retry_after) {
                            showAlert(data.message, 'warning');
                            startRetryTimer(data.retry_after);
                        } else if (data.lockout) {
                            showAlert(data.message, 'danger');
                            // Reload page to show lockout timer
                            setTimeout(() => window.location.reload(), 2000);
                        }
                        throw new Error('Rate limited');
                    });
                } else if (response.status === 403) {
                    if (contentType.includes('application/json')) {
                        const data = await response.json();
                        if (data.csrf_failed) {
                            throw new Error('CSRF verification failed. Please refresh this page and try again.');
                        }
                        throw new Error(data.message || data.error || 'Forbidden request.');
                    }
                    throw new Error('Forbidden request. Please refresh this page and try again.');
                } else if (response.status === 401) {
                    throw new Error('Session expired');
                } else if (response.status === 400) {
                    // Bad request - likely invalid password, parse JSON
                    return response.json();
                }
                throw new Error(`Server error: ${response.status}`);
            }

            if (!contentType.includes('application/json')) {
                // Usually means the backend returned an HTML redirect/login page.
                throw new Error('Unexpected response from server. Please reload and try again.');
            }

            return response.json();
        })
        .then(data => {
            if (data.success) {
                showAlert('Access granted. Redirecting...', 'success');
                // Disable form to prevent multiple submissions
                lockForm.querySelectorAll('input, button').forEach(el => el.disabled = true);
                setTimeout(() => {
                    window.location.href = data.redirect_url || '/dashboard/';
                }, 1000);
            } else {
                showAlert(data.message || 'Invalid password. Please try again.', 'danger');
                passwordInput.focus();
            }
        })
        .catch(error => {
            clearTimeout(timeoutId);
            console.error('Error:', error);
            if (error.name === 'AbortError') {
                showAlert('Request timed out. Please check your connection and try again.', 'danger');
            } else if (error.name === 'TypeError') {
                showAlert('Network error. Please check your connection and try again.', 'danger');
            } else if (error.message === 'Session expired') {
                showAlert('Your session has expired. Redirecting to login...', 'warning');
                setTimeout(() => window.location.href = '/login/', 2000);
            } else {
                showAlert(error.message || 'An error occurred. Please try again.', 'danger');
            }
            passwordInput.focus();
        })
        .finally(() => {
            setLoadingState(false);
        });
    });

    // Password visibility toggle
    togglePassword.addEventListener('click', function() {
        const isVisible = passwordInput.type === 'text';
        passwordInput.type = isVisible ? 'password' : 'text';
        const icon = this.querySelector('i');
        if (isVisible) {
            icon.className = 'bi bi-eye';
            this.setAttribute('aria-label', 'Show password');
            this.classList.remove('show-password');
        } else {
            icon.className = 'bi bi-eye-slash';
            this.setAttribute('aria-label', 'Hide password');
            this.classList.add('show-password');
        }
        
        // Announce change to screen readers
        const announcement = document.createElement('div');
        announcement.setAttribute('aria-live', 'polite');
        announcement.setAttribute('aria-atomic', 'true');
        announcement.className = 'sr-only';
        announcement.textContent = isVisible ? 'Password is now hidden' : 'Password is now visible';
        document.body.appendChild(announcement);
        setTimeout(() => announcement.remove(), 1000);
    });

    // Focus management
    passwordInput.focus();

    // Enter key handler for better UX
    passwordInput.addEventListener('keydown', function(e) {
        if (e.key === 'Enter') {
            e.preventDefault();
            lockForm.dispatchEvent(new Event('submit'));
        }
    });

    // Utility functions
    function setLoadingState(loading) {
        submitBtn.disabled = loading;
        passwordInput.disabled = loading;
        if (loading) {
            btnText.style.opacity = '0';
            spinner.classList.remove('invisible');
            spinner.setAttribute('aria-hidden', 'false');
        } else {
            btnText.style.opacity = '1';
            spinner.classList.add('invisible');
            spinner.setAttribute('aria-hidden', 'true');
        }
    }

    function showAlert(message, type) {
        // Remove existing alerts
        document.querySelectorAll('.alert').forEach(alert => alert.remove());

        const alertDiv = document.createElement('div');
        alertDiv.className = `alert alert-${type} alert-dismissible fade show mt-3`;
        alertDiv.setAttribute('role', 'alert');
        alertDiv.setAttribute('aria-live', 'polite');
        alertDiv.innerHTML = `
            ${message}
            <button type="button" class="btn-close" data-bs-dismiss="alert" aria-label="Close"></button>
        `;

        lockForm.parentNode.insertBefore(alertDiv, lockForm);

        // Auto dismiss after 5 seconds for success, 8 for others
        const dismissTime = type === 'success' ? 5000 : 8000;
        setTimeout(() => {
            if (alertDiv.parentNode) {
                alertDiv.remove();
            }
        }, dismissTime);
    }

    function startRetryTimer(seconds) {
        let remaining = seconds;
        const timer = setInterval(() => {
            remaining--;
            if (remaining <= 0) {
                clearInterval(timer);
                submitBtn.disabled = false;
                showAlert('You can try again now.', 'info');
            }
        }, 1000);
    }

    function startLockoutTimer(minutes) {
        const timerElement = document.getElementById('lockout-timer');
        if (!timerElement) return;

        let remaining = minutes * 60; // Convert to seconds

        const updateTimer = () => {
            const mins = Math.floor(remaining / 60);
            const secs = remaining % 60;
            timerElement.textContent = `${mins}:${secs.toString().padStart(2, '0')}`;

            if (remaining <= 0) {
                window.location.reload(); // Reload to re-enable form
            } else {
                remaining--;
                setTimeout(updateTimer, 1000);
            }
        };

        updateTimer();
    }

    // Accessibility: Announce page purpose
    const announcement = document.createElement('div');
    announcement.setAttribute('aria-live', 'polite');
    announcement.setAttribute('aria-atomic', 'true');
    announcement.className = 'sr-only';
    document.body.appendChild(announcement);
});