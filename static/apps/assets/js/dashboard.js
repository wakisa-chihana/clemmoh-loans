// Dashboard JavaScript - moved from inline in dashboard.html

document.addEventListener('DOMContentLoaded', function () {
    // Add loaded class to trigger CSS entrance transitions
    try {
        document.body.classList.add('loaded');
    } catch (e) {
        // safe fallback
    }

    // Hide placeholders when loan items are rendered
    ['pending-loans', 'active-loans'].forEach(function(id) {
        var container = document.getElementById(id);
        if (!container) return;
        var items = container.querySelectorAll('.d-flex.justify-content-between');
        var placeholder = container.querySelector('.text-center');
        if (items && items.length > 0) {
            if (placeholder) placeholder.style.display = 'none';
        } else {
            if (placeholder) placeholder.style.display = 'block';
        }
    });

    // Weekly Sales (repurposed to Payment History)
    const salesEl = document.getElementById('salesChart');
    let dashboardData = {};
    try {
        const el = document.getElementById('dashboard-data');
        if (el) dashboardData = JSON.parse(el.textContent || '{}');
    } catch (e) {
        dashboardData = {};
    }

    if (salesEl) {
        const ph = (dashboardData.charts && dashboardData.charts.paymentHistory) || [];
        // helper: last N month labels (e.g. "Nov 2025")
        function getLastNMonths(n) {
            const out = [];
            const now = new Date();
            for (let i = n - 1; i >= 0; i--) {
                const d = new Date(now.getFullYear(), now.getMonth() - i, 1);
                out.push(d.toLocaleString(undefined, { month: 'short', year: 'numeric' }));
            }
            return out;
        }

        // Use provided month labels when available; if no DB rows, synthesize last 6 months and zeros
        let labels, data;
        if (ph.length) {
            labels = ph.map((p, i) => (p && p.month) ? p.month : `Period ${i + 1}`);
            data = ph.map(p => (p && p.amount != null) ? Number(p.amount) : 0);
        } else {
            labels = getLastNMonths(6);
            data = Array(labels.length).fill(0);
        }

        const placeholder = document.getElementById('salesChartPlaceholder');
        if (placeholder) placeholder.classList.add('d-none');
        new Chart(salesEl.getContext('2d'), {
            type: 'line',
            data: { labels: labels, datasets: [{ label: 'Payments (MK)', data: data, borderColor: '#0d6efd', backgroundColor: 'rgba(13,110,253,0.08)', tension: 0.3, fill: true }] },
            options: {
                maintainAspectRatio: false,
                plugins: {
                    legend: { display: false },
                    tooltip: { backgroundColor: 'rgba(0,0,0,0.8)', titleColor: '#fff', bodyColor: '#fff' }
                },
                scales: {
                    y: { beginAtZero: true, grid: { color: 'rgba(0,0,0,0.1)' } }
                }
            }
        });
    }

    // Orders (repurposed to Credit Score Trend)
    const ordersEl = document.getElementById('ordersChart');
    if (ordersEl) {
        const cs = (dashboardData.charts && dashboardData.charts.creditScoreTrend) || [];
        function getLastNMonths(n) {
            const out = [];
            const now = new Date();
            for (let i = n - 1; i >= 0; i--) {
                const d = new Date(now.getFullYear(), now.getMonth() - i, 1);
                out.push(d.toLocaleString(undefined, { month: 'short', year: 'numeric' }));
            }
            return out;
        }

        let labels, data;
        if (cs.length) {
            labels = cs.map((p, i) => (p && p.month) ? p.month : `Period ${i + 1}`);
            data = cs.map(p => (p && p.score != null) ? Number(p.score) : 0);
        } else {
            labels = getLastNMonths(6);
            data = Array(labels.length).fill(0);
        }

        const placeholder = document.getElementById('ordersChartPlaceholder');
        if (placeholder) placeholder.classList.add('d-none');
        new Chart(ordersEl.getContext('2d'), {
            type: 'bar',
            data: { labels: labels, datasets: [{ label: 'Credit Score', data: data, backgroundColor: '#0d6efd', borderRadius: 4 }] },
            options: {
                maintainAspectRatio: false,
                plugins: {
                    legend: { display: false },
                    tooltip: { backgroundColor: 'rgba(0,0,0,0.8)', titleColor: '#fff', bodyColor: '#fff' }
                },
                scales: {
                    y: { beginAtZero: true, grid: { color: 'rgba(0,0,0,0.1)' } }
                }
            }
        });
    }

    // removed demo doughnut chart — all data is DB-driven
});