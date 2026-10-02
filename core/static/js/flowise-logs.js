(function () {
    'use strict';

    window.toggleGroup = function (groupId) {
        var tableHeader = document.querySelector('.group-row[data-group="' + groupId + '"]');
        var mobileHeader = document.querySelector('.mobile-group[data-group="' + groupId + '"]');
        var tableChildren = document.querySelectorAll('tr.group-' + groupId + '.group-child');
        var mobileChildren = document.querySelectorAll('.mobile-group-child.group-' + groupId);
        var isOpen = tableHeader
            ? tableHeader.classList.contains('open')
            : Boolean(mobileHeader && mobileHeader.classList.contains('open'));
        var nextState = !isOpen;

        if (tableHeader) tableHeader.classList.toggle('open', nextState);
        if (mobileHeader) mobileHeader.classList.toggle('open', nextState);
        tableChildren.forEach(function (row) { row.classList.toggle('show', nextState); });
        mobileChildren.forEach(function (card) { card.classList.toggle('show', nextState); });
    };

    document.addEventListener('DOMContentLoaded', function () {
        if (document.querySelector('[data-group="1"]')) window.toggleGroup('1');
    });
}());
