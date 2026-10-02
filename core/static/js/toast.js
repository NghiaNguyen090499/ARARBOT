'use strict';

/**
 * Toast Notification System
 * Usage: Toast.success('Done!'), Toast.error('Failed'), Toast.info('Note'), Toast.warning('Watch out')
 */
var Toast = (function() {
    var container = null;
    var iconPaths = {
        success: 'M9 16.17 4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41z',
        error: 'M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm1 15h-2v-2h2v2zm0-4h-2V7h2v6z',
        warning: 'M1 21h22L12 2 1 21zm12-3h-2v-2h2v2zm0-4h-2v-4h2v4z',
        info: 'M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm1 15h-2v-6h2v6zm0-8h-2V7h2v2z'
    };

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

    function createIcon(type) {
        var ns = 'http://www.w3.org/2000/svg';
        var wrapper = document.createElement('span');
        var svg = document.createElementNS(ns, 'svg');
        var path = document.createElementNS(ns, 'path');

        wrapper.className = 'toast-icon';
        svg.setAttribute('viewBox', '0 0 24 24');
        svg.setAttribute('width', '18');
        svg.setAttribute('height', '18');
        svg.setAttribute('fill', 'currentColor');
        svg.setAttribute('aria-hidden', 'true');
        svg.setAttribute('focusable', 'false');
        path.setAttribute('d', iconPaths[type] || iconPaths.info);

        svg.appendChild(path);
        wrapper.appendChild(svg);
        return wrapper;
    }

    function show(message, type, duration) {
        type = type || 'info';
        if (!iconPaths[type]) type = 'info';
        duration = duration || 4000;

        var toast = document.createElement('div');
        toast.className = 'toast toast-' + type;
        toast.setAttribute('role', 'alert');

        var messageNode = document.createElement('span');
        var closeButton = document.createElement('button');

        messageNode.className = 'toast-message';
        messageNode.textContent = message == null ? '' : String(message);

        closeButton.className = 'toast-close';
        closeButton.type = 'button';
        closeButton.setAttribute('aria-label', 'Dismiss');
        closeButton.textContent = '\u00d7';
        closeButton.addEventListener('click', function() {
            dismiss(toast);
        });

        toast.appendChild(createIcon(type));
        toast.appendChild(messageNode);
        toast.appendChild(closeButton);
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
