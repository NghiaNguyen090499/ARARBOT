(function () {
    'use strict';

    window.editLabel = function (id, name, keywords, description, priority, isActive) {
        document.getElementById('edit_label_id').value = id;
        document.getElementById('edit_label_name').value = name;
        document.getElementById('edit_label_keywords').value = keywords;
        document.getElementById('edit_label_description').value = description || '';
        document.getElementById('edit_label_priority').value = priority;
        document.getElementById('edit_label_is_active').checked = isActive === true || isActive === 'true';
        var form = document.getElementById('editLabelForm');
        form.hidden = false;
        form.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    };

    window.cancelEditLabel = function () {
        document.getElementById('editLabelForm').hidden = true;
    };

    document.addEventListener('DOMContentLoaded', function () {
        var form = document.getElementById('editLabelForm');
        if (form && form.style.display === 'none') {
            form.style.removeProperty('display');
            form.hidden = true;
        }
        document.querySelectorAll('.edit-label-btn').forEach(function (button) {
            button.addEventListener('click', function () {
                window.editLabel(
                    button.dataset.id,
                    button.dataset.name,
                    button.dataset.keywords,
                    button.dataset.description,
                    parseInt(button.dataset.priority, 10),
                    button.dataset.active === 'true'
                );
            });
        });
    });
}());
