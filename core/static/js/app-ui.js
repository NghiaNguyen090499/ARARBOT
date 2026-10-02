(function() {
    'use strict';

    var debugEnabled = /(?:^|[?&])debug=1(?:&|$)/.test(window.location.search);

    if (!debugEnabled && window.console) {
        var noop = function() {};
        window.console.log = noop;
        window.console.debug = noop;
    }

    function toText(value) {
        if (value === null || value === undefined) return '';
        return String(value);
    }

    function clear(node) {
        while (node && node.firstChild) {
            node.removeChild(node.firstChild);
        }
    }

    function textNode(value) {
        return document.createTextNode(toText(value));
    }

    function appendTextWithBreaks(node, value) {
        var parts = toText(value).replace(/\\n/g, '\n').split('\n');
        parts.forEach(function(part, index) {
            if (index > 0) {
                node.appendChild(document.createElement('br'));
            }
            node.appendChild(textNode(part));
        });
    }

    function setText(node, value) {
        if (!node) return;
        node.textContent = toText(value);
    }

    function enhanceDocument() {
        document.querySelectorAll('.app-nav-item.active, .app-subnav a.active').forEach(function(link) {
            link.setAttribute('aria-current', 'page');
        });

        document.querySelectorAll('a[target="_blank"]').forEach(function(link) {
            var rel = new Set((link.getAttribute('rel') || '').split(/\s+/).filter(Boolean));
            rel.add('noopener');
            rel.add('noreferrer');
            link.setAttribute('rel', Array.from(rel).join(' '));
        });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', enhanceDocument, { once: true });
    } else {
        enhanceDocument();
    }

    window.ChatDashUI = Object.freeze({
        clear: clear,
        text: textNode,
        setText: setText,
        appendTextWithBreaks: appendTextWithBreaks,
        enhanceDocument: enhanceDocument,
        debugEnabled: debugEnabled
    });
})();
