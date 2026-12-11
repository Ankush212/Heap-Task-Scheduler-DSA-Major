/* TaskFlow Shared Client Utilities, CSRF API Client, Heap Visualizer & Modals */
(function () {
  const escMap = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  window.esc = s => String(s ?? '').replace(/[&<>"']/g, c => escMap[c]);

  window.getCsrfToken = () => {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute('content') : '';
  };

  window.api = async function (url, options = {}) {
    const opts = { ...options };
    opts.headers = { ...(options.headers || {}) };
    const method = (opts.method || 'GET').toUpperCase();
    if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
      opts.headers['X-CSRFToken'] = window.getCsrfToken();
      if (opts.body && typeof opts.body === 'object' && !(opts.body instanceof FormData)) {
        opts.headers['Content-Type'] = 'application/json';
        opts.body = JSON.stringify(opts.body);
      }
    }
    const res = await fetch(url, opts);
    let data = {};
    try {
      data = await res.json();
    } catch (_) {
      data = {};
    }
    if (!res.ok) {
      throw new Error(data.error || data.message || `Request failed (${res.status})`);
    }
    return data;
  };

  window.showToast = function (message, type = 'success') {
    const container = document.getElementById('tfToastContainer');
    if (!container) return;
    const iconMap = {
      success: 'fa-circle-check text-success',
      danger: 'fa-circle-exclamation text-danger',
      warning: 'fa-triangle-exclamation text-warning',
      info: 'fa-circle-info text-info'
    };
    const id = 'toast-' + Date.now() + '-' + Math.floor(Math.random() * 1000);
    const el = document.createElement('div');
    el.id = id;
    el.className = 'toast align-items-center border-0 shadow-lg mb-2';
    el.setAttribute('role', 'alert');
    el.innerHTML = `
      <div class="d-flex bg-white rounded-3 border p-2 px-3 align-items-center">
        <i class="fa-solid ${iconMap[type] || iconMap.info} me-2 fs-5"></i>
        <div class="toast-body p-1 flex-grow-1 text-dark fw-medium">${window.esc(message)}</div>
        <button type="button" class="btn-close ms-2" data-bs-dismiss="toast" aria-label="Close"></button>
      </div>`;
    container.appendChild(el);
    const bsToast = bootstrap.Toast.getOrCreateInstance(el, { delay: 3800 });
    el.addEventListener('hidden.bs.toast', () => el.remove());
    bsToast.show();
  };

  window.confirmAction = function ({ title = 'Confirm Action', message = 'Are you sure?', confirmText = 'Confirm', confirmClass = 'btn-danger' }) {
    return new Promise(resolve => {
      const modalEl = document.getElementById('tfConfirmModal');
      if (!modalEl) {
        resolve(window.confirm(message));
        return;
      }
      document.getElementById('tfConfirmTitle').textContent = title;
      document.getElementById('tfConfirmMessage').textContent = message;
      const okBtn = document.getElementById('tfConfirmBtn');
      okBtn.textContent = confirmText;
      okBtn.className = `btn ${confirmClass}`;

      const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
      let decided = false;
      const onConfirm = () => {
        decided = true;
        cleanup();
        modal.hide();
        resolve(true);
      };
      const onHide = () => {
        if (!decided) {
          cleanup();
          resolve(false);
        }
      };
      const cleanup = () => {
        okBtn.removeEventListener('click', onConfirm);
        modalEl.removeEventListener('hidden.bs.modal', onHide);
      };
      okBtn.addEventListener('click', onConfirm);
      modalEl.addEventListener('hidden.bs.modal', onHide);
      modal.show();
    });
  };

  window.priorityBadge = function (p, label) {
    const labels = { 1: 'Critical', 2: 'High', 3: 'Medium', 4: 'Low', 5: 'Very Low' };
    const text = label || labels[p] || 'Unknown';
    return `<span class="priority-badge p${Number(p)}">P${Number(p)} · ${window.esc(text)}</span>`;
  };

  window.formatDate = function (iso) {
    if (!iso) return '—';
    const d = new Date(iso + (iso.endsWith('Z') ? '' : 'Z'));
    if (isNaN(d.getTime())) return iso;
    return d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  };

  // Sidebar toggle & responsive drawer
  document.addEventListener('DOMContentLoaded', () => {
    const shell = document.getElementById('tfShell');
    const toggleBtn = document.getElementById('tfSidebarToggle');
    const backdrop = document.getElementById('tfBackdrop');

    if (shell) {
      if (window.innerWidth >= 992 && localStorage.getItem('tf_sidebar_collapsed') === '1') {
        shell.classList.add('sidebar-collapsed');
      }
      if (toggleBtn) {
        toggleBtn.addEventListener('click', () => {
          if (window.innerWidth < 992) {
            shell.classList.toggle('mobile-open');
          } else {
            shell.classList.toggle('sidebar-collapsed');
            localStorage.setItem('tf_sidebar_collapsed', shell.classList.contains('sidebar-collapsed') ? '1' : '0');
          }
        });
      }
      if (backdrop) {
        backdrop.addEventListener('click', () => shell.classList.remove('mobile-open'));
      }
    }

    // Load live notification dropdown items if present
    const notifBtn = document.getElementById('tfNotifBtn');
    const notifList = document.getElementById('tfNotifList');
    const unreadBadge = document.getElementById('tfUnreadBadge');

    window.refreshUnreadBadge = async function () {
      if (!unreadBadge || !notifBtn || notifBtn.dataset.mode !== 'user-notifications') return;
      try {
        const d = await window.api('/api/notifications');
        const c = d.unread_count || 0;
        unreadBadge.textContent = c > 9 ? '9+' : String(c);
        unreadBadge.classList.toggle('d-none', c === 0);
      } catch (_) {}
    };

    if (notifBtn && notifList) {
      window.refreshUnreadBadge();
      notifBtn.addEventListener('show.bs.dropdown', async () => {
        const endpoint = notifBtn.dataset.endpoint || '/api/dashboard';
        try {
          const d = await window.api(endpoint);
          if (notifBtn.dataset.mode === 'user-notifications') {
            const notifs = d.notifications || [];
            if (!notifs.length) {
              notifList.innerHTML = '<div class="text-muted small text-center py-3">No notifications yet.</div>';
              return;
            }
            notifList.innerHTML = notifs.slice(0, 6).map(n => `
              <div class="px-3 py-2 border-bottom small ${n.is_read ? '' : 'bg-light'}">
                <div class="fw-semibold text-dark">${window.esc(n.title)}</div>
                <div class="text-muted text-truncate" style="max-width:265px">${window.esc(n.message)}</div>
                <div class="text-muted" style="font-size:0.7rem">${window.formatDate(n.created_at)}</div>
              </div>
            `).join('');
            return;
          }
          const logs = d.recent_activity || [];
          if (!logs.length) {
            notifList.innerHTML = '<div class="text-muted small text-center py-3">No recent activity yet.</div>';
            return;
          }
          notifList.innerHTML = logs.slice(0, 6).map(l => `
            <div class="px-3 py-2 border-bottom small">
              <div class="fw-semibold text-dark">${window.esc(l.action.replaceAll('_', ' '))}</div>
              <div class="text-muted text-truncate" style="max-width:260px">${window.esc(l.details)}</div>
              <div class="text-muted" style="font-size:0.7rem">${window.formatDate(l.timestamp)}</div>
            </div>
          `).join('');
        } catch (_) {
          notifList.innerHTML = '<div class="text-muted small text-center py-3">Unable to load notifications.</div>';
        }
      });
    }
  });

  // Reusable Binary Min-Heap SVG Renderer
  let prevHeapIds = new Set();
  window.renderHeapTree = function (svgEl, arrayContainerEl, arrayData, onNodeClick, compact = false) {
    const arr = arrayData || [];
    const currentIds = new Set(arr.map(t => t.task_id));
    const colors = ['', '#EF4444', '#F97316', '#EAB308', '#3B82F6', '#64748B'];

    if (arrayContainerEl) {
      if (!arr.length) {
        arrayContainerEl.innerHTML = '<span class="text-muted small">[] (empty heap)</span>';
      } else {
        arrayContainerEl.innerHTML = arr.map((t, i) => `
          <span class="heap-array-chip ${i === 0 ? 'root-chip' : ''}" title="${window.esc(t.name)}">
            <span class="text-muted">[${i}]</span>
            <strong>${window.esc(t.task_id)}</strong>
            <span>(p${t.priority},#${t.arrival})</span>
          </span>
        `).join('');
      }
    }

    if (!svgEl) return;
    if (!arr.length) {
      svgEl.setAttribute('viewBox', '0 0 600 110');
      svgEl.setAttribute('width', '600');
      svgEl.setAttribute('height', '110');
      svgEl.innerHTML = `<text x="300" y="60" text-anchor="middle" fill="#64748B" font-size="14">Heap is empty — insert a task to visualize the binary min-heap tree.</text>`;
      prevHeapIds = currentIds;
      return;
    }

    const levels = Math.floor(Math.log2(arr.length)) + 1;
    const minW = compact ? 520 : 760;
    const stepW = compact ? 92 : 105;
    const width = Math.max(minW, Math.pow(2, levels - 1) * stepW);
    const height = levels * 92 + 35;

    const pos = i => {
      const l = Math.floor(Math.log2(i + 1));
      const k = i + 1 - Math.pow(2, l);
      return [((k + 0.5) / Math.pow(2, l)) * width, l * 88 + 44];
    };

    let markup = '';
    arr.forEach((t, i) => {
      if (i > 0) {
        const [px, py] = pos((i - 1) >> 1);
        const [cx, cy] = pos(i);
        markup += `<line x1="${px}" y1="${py}" x2="${cx}" y2="${cy}" stroke="#CBD5E1" stroke-width="2" />`;
      }
    });

    arr.forEach((t, i) => {
      const [x, y] = pos(i);
      const isNew = !prevHeapIds.has(t.task_id);
      const fill = colors[t.priority] || '#64748B';
      const textFill = t.priority === 3 ? '#1E293B' : '#FFFFFF';
      markup += `
        <g class="heap-node ${i === 0 ? 'is-root' : ''} ${isNew ? 'node-new' : ''}" data-idx="${i}">
          ${i === 0 ? `<circle class="heap-root-pulse" cx="${x}" cy="${y}" r="28" />` : ''}
          <circle class="main-circle" cx="${x}" cy="${y}" r="28" fill="${fill}" stroke="#FFFFFF" stroke-width="2.5" />
          <text x="${x}" y="${y - 3}" text-anchor="middle" fill="${textFill}" font-size="11" font-weight="700">${window.esc(t.task_id)}</text>
          <text x="${x}" y="${y + 11}" text-anchor="middle" fill="${textFill}" font-size="9.5" font-weight="600">P${t.priority} · #${t.arrival}</text>
          <text x="${x}" y="${y + 40}" text-anchor="middle" fill="#64748B" font-size="9">[${i}]${i === 0 ? ' NEXT' : ''}</text>
          <title>${window.esc(t.task_id + ' – ' + t.name + ' (Priority ' + t.priority + ', Arrival #' + t.arrival + ')')}</title>
        </g>
      `;
    });

    svgEl.setAttribute('viewBox', `0 0 ${width} ${height}`);
    if (compact) {
      svgEl.style.width = '100%';
      svgEl.style.height = 'auto';
      svgEl.removeAttribute('width');
      svgEl.removeAttribute('height');
    } else {
      svgEl.style.width = '';
      svgEl.style.height = '';
      svgEl.setAttribute('width', width);
      svgEl.setAttribute('height', height);
    }
    svgEl.innerHTML = markup;

    if (typeof onNodeClick === 'function') {
      svgEl.querySelectorAll('.heap-node').forEach(node => {
        node.addEventListener('click', () => {
          const idx = Number(node.getAttribute('data-idx'));
          if (arr[idx]) onNodeClick(arr[idx], idx);
        });
      });
    }
    prevHeapIds = currentIds;
  };
})();
