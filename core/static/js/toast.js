/**
 * Toast Notification System
 * Usage: Toast.success('Done!'), Toast.error('Failed'), Toast.info('Note'), Toast.warning('Watch out')
 */
var Toast = (function() {
    var container = null;

    function getContainer() {
        if (!container) {
            container = document.createElement('div');
            container.id = 'toast-container';
            container.setAttribute('aria-live', 'polite');
            container.setAttribute('aria-atomic', 'true');
            document.body.appendChild(container);
        }
        return container;
    }

    function show(message, type, duration) {
        type = type || 'info';
        duration = duration || 4000;

        var toast = document.createElement('div');
        toast.className = 'toast toast-' + type;
        toast.setAttribute('role', 'alert');

        var icons = {
            success: '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M9 16.17L4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41z"/></svg>',
            error: '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm1 15h-2v-2h2v2zm0-4h-2V7h2v6z"/></svg>',
            warning: '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M1 21h22L12 2 1 21zm12-3h-2v-2h2v2zm0-4h-2v-4h2v4z"/></svg>',
            info: '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm1 15h-2v-6h2v6zm0-8h-2V7h2v2z"/></svg>'
        };

        toast.innerHTML =
            '<span class="toast-icon">' + (icons[type] || icons.info) + '</span>' +
            '<span class="toast-message">' + message + '</span>' +
            '<button class="toast-close" aria-label="Dismiss">&times;</button>';

        toast.querySelector('.toast-close').addEventListener('click', function() {
            dismiss(toast);
        });

        getContainer().appendChild(toast);

        // Trigger animation
        requestAnimationFrame(function() {
            toast.classList.add('toast-show');
        });

        // Auto dismiss
        if (duration > 0) {
            setTimeout(function() { dismiss(toast); }, duration);
        }

        return toast;
    }

    function dismiss(toast) {
        if (!toast || toast.classList.contains('toast-hide')) return;
        toast.classList.remove('toast-show');
        toast.classList.add('toast-hide');
        setTimeout(function() {
            if (toast.parentNode) toast.parentNode.removeChild(toast);
        }, 300);
    }

    return {
        success: function(msg, dur) { return show(msg, 'success', dur); },
        error: function(msg, dur) { return show(msg, 'error', dur || 6000); },
        warning: function(msg, dur) { return show(msg, 'warning', dur); },
        info: function(msg, dur) { return show(msg, 'info', dur); }
    };
})();
