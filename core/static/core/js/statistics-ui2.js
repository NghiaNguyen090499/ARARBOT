(function () {
    function getCookie(name) {
        const parts = document.cookie ? document.cookie.split(";") : [];
        for (const part of parts) {
            const cookie = part.trim();
            if (cookie.startsWith(name + "=")) {
                return decodeURIComponent(cookie.slice(name.length + 1));
            }
        }
        return "";
    }

    function scaleBars(selector, maxSize, unit, minSize) {
        const items = Array.from(document.querySelectorAll(selector));
        if (!items.length) {
            return;
        }

        let maxValue = 0;
        for (const item of items) {
            const value = Number.parseFloat(item.dataset.value || item.dataset.height || "0");
            if (value > maxValue) {
                maxValue = value;
            }
        }

        for (const item of items) {
            const rawValue = Number.parseFloat(item.dataset.value || item.dataset.height || "0");
            if (maxValue <= 0 || rawValue <= 0) {
                item.style.height = unit === "%" ? "3%" : "0.9rem";
                continue;
            }
            let size = (rawValue / maxValue) * maxSize;
            if (size < minSize) {
                size = minSize;
            }
            item.style.height = size + unit;
        }
    }

    function trapFocus(event, container) {
        const focusables = Array.from(
            container.querySelectorAll(
                'a[href], button:not([disabled]), textarea, input, select, [tabindex]:not([tabindex="-1"])'
            )
        ).filter((element) => !element.hasAttribute("hidden"));

        if (!focusables.length) {
            return;
        }

        const first = focusables[0];
        const last = focusables[focusables.length - 1];

        if (event.shiftKey && document.activeElement === first) {
            event.preventDefault();
            last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
            event.preventDefault();
            first.focus();
        }
    }

    function parseNeedsList(rawList, fallbackNeed) {
        try {
            const parsed = JSON.parse(rawList || "[]");
            if (Array.isArray(parsed) && parsed.length) {
                return parsed.filter(Boolean);
            }
        } catch (error) {
            // Ignore malformed data and fall back to the latest need string.
        }

        return fallbackNeed ? [fallbackNeed] : [];
    }

    function resetModalBody(body) {
        body.replaceChildren();
        const placeholder = document.createElement("p");
        placeholder.className = "stats-modal__placeholder";
        placeholder.textContent = "Chọn một khách hàng để xem nhu cầu chi tiết.";
        body.appendChild(placeholder);
    }

    function renderNeedsModal(body, trigger) {
        body.replaceChildren();

        const customerName = (trigger.dataset.customerName || "").trim();
        const fallbackNeed = (trigger.dataset.customerNeeds || "").trim();
        const needs = parseNeedsList(trigger.dataset.customerNeedsList, fallbackNeed);

        if (customerName && customerName !== "-") {
            const customer = document.createElement("div");
            customer.className = "stats-modal__customer";

            const label = document.createElement("div");
            label.className = "stats-field__label";
            label.textContent = "Khách hàng";

            const value = document.createElement("div");
            value.textContent = customerName;

            customer.append(label, value);
            body.appendChild(customer);
        }

        if (!needs.length) {
            const empty = document.createElement("p");
            empty.className = "stats-modal__placeholder";
            empty.textContent = "Chưa có thông tin nhu cầu.";
            body.appendChild(empty);
            return;
        }

        const list = document.createElement("ul");
        list.className = "stats-needs-list";

        needs.forEach((need, index) => {
            const item = document.createElement("li");
            item.className = "stats-needs-item";

            const badge = document.createElement("span");
            badge.className = "stats-needs-item__index";
            badge.textContent = String(index + 1);

            const text = document.createElement("span");
            text.textContent = need;

            item.append(badge, text);
            list.appendChild(item);
        });

        body.appendChild(list);
    }

    document.addEventListener("DOMContentLoaded", function () {
        const page = document.getElementById("statisticsPage");
        if (!page) {
            return;
        }

        const form = document.getElementById("statisticsFilterForm");
        const timeRange = document.getElementById("timeRange");
        const dateFrom = document.getElementById("dateFrom");
        const dateTo = document.getElementById("dateTo");
        const hasPhone = document.getElementById("hasPhone");
        const clearButton = document.getElementById("clearDateBtn");
        const reloadButton = document.getElementById("statisticsReloadBtn");
        const syncButton = document.getElementById("statisticsSyncBtn");
        const syncStatus = document.getElementById("statisticsSyncStatus");
        const modalBackdrop = document.getElementById("customerNeedsModal");
        const modal = modalBackdrop ? modalBackdrop.querySelector(".stats-modal") : null;
        const modalBody = document.getElementById("customerNeedsModalBody");

        let lastFocusedElement = null;

        function submitFilterForm() {
            if (!form) {
                return;
            }
            if (typeof form.requestSubmit === "function") {
                form.requestSubmit();
                return;
            }
            form.submit();
        }

        function setSyncStatus(message, state) {
            if (!syncStatus) {
                return;
            }
            syncStatus.textContent = message || "";
            if (state) {
                syncStatus.dataset.state = state;
            } else {
                delete syncStatus.dataset.state;
            }
        }

        function closeModal() {
            if (!modalBackdrop || !modalBody) {
                return;
            }
            modalBackdrop.hidden = true;
            document.body.classList.remove("stats-body-lock");
            resetModalBody(modalBody);
            if (lastFocusedElement instanceof HTMLElement) {
                lastFocusedElement.focus();
            }
        }

        function openModal(trigger) {
            if (!modalBackdrop || !modal || !modalBody) {
                return;
            }
            lastFocusedElement = document.activeElement;
            renderNeedsModal(modalBody, trigger);
            modalBackdrop.hidden = false;
            document.body.classList.add("stats-body-lock");
            const closeButton = modal.querySelector("[data-close-modal]");
            if (closeButton instanceof HTMLElement) {
                closeButton.focus();
            } else {
                modal.focus();
            }
        }

        if (timeRange) {
            timeRange.addEventListener("change", submitFilterForm);
        }

        document.querySelectorAll("[data-quick-range]").forEach((button) => {
            button.addEventListener("click", function () {
                const days = Number.parseInt(button.dataset.quickRange || "7", 10);
                const today = new Date();
                const from = new Date(today);
                from.setDate(today.getDate() - (days - 1));

                const format = (date) => {
                    const month = String(date.getMonth() + 1).padStart(2, "0");
                    const day = String(date.getDate()).padStart(2, "0");
                    return date.getFullYear() + "-" + month + "-" + day;
                };

                if (timeRange) {
                    timeRange.value = String(days);
                }
                if (dateFrom) {
                    dateFrom.value = format(from);
                }
                if (dateTo) {
                    dateTo.value = format(today);
                }

                submitFilterForm();
            });
        });

        if (clearButton) {
            clearButton.addEventListener("click", function () {
                if (dateFrom) {
                    dateFrom.value = "";
                }
                if (dateTo) {
                    dateTo.value = "";
                }
                if (hasPhone) {
                    hasPhone.value = "";
                }

                const url = new URL(page.dataset.statisticsUrl, window.location.origin);
                url.searchParams.set("days", timeRange ? timeRange.value : "7");
                window.location.assign(url.toString());
            });
        }

        if (reloadButton) {
            reloadButton.addEventListener("click", function () {
                window.location.reload();
            });
        }

        if (syncButton) {
            syncButton.addEventListener("click", async function () {
                if (syncButton.disabled) {
                    return;
                }

                syncButton.disabled = true;
                syncButton.setAttribute("aria-busy", "true");
                setSyncStatus("Đang đồng bộ...", "loading");

                try {
                    const response = await fetch(page.dataset.syncUrl, {
                        method: "POST",
                        headers: {
                            "Content-Type": "application/json",
                            "X-CSRFToken": getCookie("csrftoken"),
                        },
                        body: JSON.stringify({
                            limit: 50,
                            messages_limit: 100,
                            sync_profiles: true,
                        }),
                    });

                    const data = await response.json().catch(function () {
                        return {};
                    });

                    if (!response.ok || !data.success) {
                        throw new Error(data.error || "Sync thất bại");
                    }

                    let fetched = 0;
                    let saved = 0;
                    if (Array.isArray(data.results)) {
                        data.results.forEach(function (result) {
                            fetched += Number(result.conversations_fetched || 0);
                            saved += Number(result.messages_saved || 0);
                        });
                    }

                    setSyncStatus("✓ " + fetched + " hội thoại, " + saved + " tin nhắn mới", "success");
                } catch (error) {
                    setSyncStatus(error.message || "Sync thất bại", "error");
                } finally {
                    syncButton.disabled = false;
                    syncButton.removeAttribute("aria-busy");
                }
            });
        }

        document.querySelectorAll("[data-open-needs-modal]").forEach((trigger) => {
            trigger.addEventListener("click", function () {
                openModal(trigger);
            });
        });

        if (modalBackdrop && modal) {
            modalBackdrop.addEventListener("click", function (event) {
                if (event.target === modalBackdrop) {
                    closeModal();
                }
            });

            const closeButton = modal.querySelector("[data-close-modal]");
            if (closeButton) {
                closeButton.addEventListener("click", closeModal);
            }

            document.addEventListener("keydown", function (event) {
                if (modalBackdrop.hidden) {
                    return;
                }
                if (event.key === "Escape") {
                    closeModal();
                    return;
                }
                if (event.key === "Tab") {
                    trapFocus(event, modal);
                }
            });

            if (modalBody) {
                resetModalBody(modalBody);
            }
        }

        scaleBars(".stats-bar[data-height]", 90, "%", 6);
        scaleBars(".stats-channel-bar[data-value]", 150, "px", 18);
    });
})();
