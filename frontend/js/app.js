/**
 * HDRI Drone Render Platform - Frontend App
 * Handles: navigation, task creation, progress SSE, asset browsing
 */

const API_BASE = window.location.origin;

// ── Navigation ──
document.querySelectorAll('.nav-item').forEach(btn => {
    btn.addEventListener('click', () => {
        const page = btn.dataset.page;
        document.querySelectorAll('.nav-item').forEach(n => n.classList.remove('active'));
        btn.classList.add('active');
        document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
        document.getElementById(`page-${page}`).classList.add('active');

        // Refresh data on page switch
        if (page === 'dashboard') refreshDashboard();
        if (page === 'tasks') loadTasks();
        if (page === 'assets') { loadModels(); loadHdri(); }
        if (page === 'settings') loadSettings();
    });
});

// ── Initial Load ──
document.addEventListener('DOMContentLoaded', async () => {
    await checkHealth();
    await loadModels();
    await loadHdri();
    await loadTasks();
    populateModelSelect();
});

// ── Health Check ──
async function checkHealth() {
    try {
        const res = await fetch('/api/health');
        const data = await res.json();
        const dot = document.getElementById('status-dot');
        dot.className = `status-dot ${data.status === 'ok' ? 'online' : 'offline'}`;
        document.getElementById('status-text').textContent = data.status === 'ok' ? '在线' : '离线';

        const blender = data.blender;
        document.getElementById('blender-status').textContent =
            blender.available ? `✅ ${blender.path || '就绪'}` : '❌ 未检测到';

        if (blender.gpu) {
            document.getElementById('info-gpu').textContent =
                blender.gpu.devices.join(', ') || '无 GPU';
        } else {
            document.getElementById('info-gpu').textContent = '未检测';
        }
        document.getElementById('info-blender').textContent =
            blender.available ? '就绪' : '❌ 未找到';
        document.getElementById('info-models').textContent = `${data.assets.models} 个`;
        document.getElementById('info-hdri').textContent = `${data.assets.hdri} 个`;
    } catch (e) {
        document.getElementById('status-text').textContent = '连接失败';
        document.getElementById('status-dot').className = 'status-dot offline';
    }
}

// ── Dashboard ──
async function refreshDashboard() {
    try {
        const res = await fetch('/api/tasks');
        const tasks = await res.json();
        document.getElementById('stat-total').textContent = tasks.length;
        document.getElementById('stat-running').textContent = tasks.filter(t => t.status === 'running').length;
        document.getElementById('stat-completed').textContent = tasks.filter(t => t.status === 'completed').length;

        const hdri = document.querySelectorAll('#hdri-grid .asset-card').length;
        const models = document.querySelectorAll('#model-grid .asset-card').length;
        document.getElementById('stat-assets').textContent = `${models} 模型 / ${hdri} HDRI`;

        // Recent tasks table
        const tbody = document.getElementById('dashboard-task-list');
        if (tasks.length === 0) {
            tbody.innerHTML = '<tr><td colspan="5" style="text-align:center;color:var(--text-secondary);">暂无任务</td></tr>';
            return;
        }
        tbody.innerHTML = tasks.slice(0, 10).map(t => `
            <tr onclick="showTaskDetail(${t.id})" style="cursor:pointer;">
                <td>#${t.id}</td>
                <td>${t.name || t.model_name || '-'}</td>
                <td><span class="badge-status badge-${t.status}">${statusText(t.status)}</span></td>
                <td>${Math.round(t.progress * 100)}%</td>
                <td>${formatTime(t.created_at)}</td>
            </tr>
        `).join('');
    } catch (e) {
        console.error('Dashboard refresh error:', e);
    }
}

// ── Task Management ──
async function loadTasks() {
    try {
        const res = await fetch('/api/tasks');
        const tasks = await res.json();
        const tbody = document.getElementById('task-list-body');
        if (tasks.length === 0) {
            tbody.innerHTML = '<tr><td colspan="8" style="text-align:center;color:var(--text-secondary);">暂无任务</td></tr>';
            return;
        }
        tbody.innerHTML = tasks.map(t => `
            <tr onclick="showTaskDetail(${t.id})" style="cursor:pointer;">
                <td>#${t.id}</td>
                <td>${t.name || '-'}</td>
                <td>${t.model_name || '未知'}</td>
                <td>${t.num_images}</td>
                <td><span class="badge-status badge-${t.status}">${statusText(t.status)}</span></td>
                <td>
                    <div class="progress-bar-container" style="width:100px;">
                        <div class="progress-bar-fill" style="width:${t.progress * 100}%"></div>
                    </div>
                    ${Math.round(t.progress * 100)}%
                </td>
                <td>${formatTime(t.created_at)}</td>
                <td>
                    <button class="btn btn-sm btn-secondary" onclick="event.stopPropagation();showTaskDetail(${t.id})">
                        <i class="bi-eye"></i>
                    </button>
                    <button class="btn btn-sm btn-danger" onclick="event.stopPropagation();deleteTask(${t.id})">
                        <i class="bi-trash"></i>
                    </button>
                </td>
            </tr>
        `).join('');
    } catch (e) {
        console.error('Load tasks error:', e);
    }
}

let currentDetailTaskId = null;
let sseConnection = null;

async function showTaskDetail(id) {
    currentDetailTaskId = id;
    document.getElementById('task-detail').style.display = 'block';

    try {
        const res = await fetch(`/api/tasks/${id}`);
        const t = await res.json();

        document.getElementById('detail-id').textContent = t.id;
        document.getElementById('detail-name').textContent = t.name || '-';
        document.getElementById('detail-model').textContent = `${t.model_name} (${t.model_path || ''})`;
        document.getElementById('detail-hdri').textContent = t.hdri_name || '自动';
        document.getElementById('detail-resolution').textContent = `${t.width}×${t.height}`;
        document.getElementById('detail-samples').textContent = t.samples;
        document.getElementById('detail-status').innerHTML = `<span class="badge-status badge-${t.status}">${statusText(t.status)}</span>`;
        document.getElementById('detail-created').textContent = formatTime(t.created_at);
        document.getElementById('detail-progress-bar').style.width = `${t.progress * 100}%`;
        document.getElementById('detail-progress-text').textContent = `${t.current_frame || 0} / ${t.total_frames || t.num_images} 张`;

        document.getElementById('btn-cancel-task').style.display =
            (t.status === 'running' || t.status === 'pending') ? '' : 'none';
        document.getElementById('btn-view-outputs').style.display =
            t.status === 'completed' ? '' : 'none';

        // Connect SSE for real-time updates
        connectSSE(id);

        // Load logs
        loadLogs(id);

    } catch (e) {
        console.error('Show task detail error:', e);
    }
}

function connectSSE(taskId) {
    if (sseConnection) {
        sseConnection.close();
        sseConnection = null;
    }

    const evtSource = new EventSource(`/api/tasks/${taskId}/progress`);
    sseConnection = evtSource;

    evtSource.onmessage = async (event) => {
        try {
            const data = JSON.parse(event.data);

            if (data.type === 'state' || data.type === 'progress') {
                const pct = data.value !== undefined ? data.value : data.progress;
                document.getElementById('detail-progress-bar').style.width = `${pct * 100}%`;

                // Reload task for fresh counts
                const res = await fetch(`/api/tasks/${taskId}`);
                const t = await res.json();
                document.getElementById('detail-progress-text').textContent =
                    `${t.current_frame || 0} / ${t.total_frames || t.num_images} 张`;
                document.getElementById('detail-status').innerHTML =
                    `<span class="badge-status badge-${t.status}">${statusText(t.status)}</span>`;
            }

            if (data.type === 'log' && data.line) {
                appendLog(data.line);
            }

            if (data.type === 'done') {
                document.getElementById('detail-status').innerHTML =
                    `<span class="badge-status badge-${data.status}">${statusText(data.status)}</span>`;
                document.getElementById('btn-cancel-task').style.display = 'none';
                document.getElementById('btn-view-outputs').style.display =
                    data.status === 'completed' ? '' : 'none';
                if (data.status === 'completed') {
                    loadOutputs(taskId);
                }
                refreshDashboard();
                loadTasks();
            }
        } catch (e) {
            console.error('SSE parse error:', e);
        }
    };

    evtSource.onerror = () => {
        // Will auto-reconnect
    };
}

function closeDetail() {
    if (sseConnection) {
        sseConnection.close();
        sseConnection = null;
    }
    currentDetailTaskId = null;
    document.getElementById('task-detail').style.display = 'none';
}

async function cancelTask() {
    if (!currentDetailTaskId) return;
    if (!confirm('确定要取消这个任务吗？')) return;

    try {
        await fetch(`/api/tasks/${currentDetailTaskId}/cancel`, { method: 'POST' });
        document.getElementById('btn-cancel-task').style.display = 'none';
        document.getElementById('detail-status').innerHTML =
            '<span class="badge-status badge-cancelled">已取消</span>';
        loadTasks();
        refreshDashboard();
    } catch (e) {
        console.error('Cancel error:', e);
    }
}

async function deleteTask(id) {
    if (!confirm('确定要删除这个任务吗？')) return;
    try {
        await fetch(`/api/tasks/${id}`, { method: 'DELETE' });
        if (currentDetailTaskId === id) closeDetail();
        loadTasks();
        refreshDashboard();
    } catch (e) {
        console.error('Delete error:', e);
    }
}

function appendLog(line) {
    const container = document.getElementById('detail-logs');
    const div = document.createElement('div');
    div.className = 'log-line';
    if (line.includes('ERROR') || line.includes('Error')) div.className += ' error';
    else if (line.includes('WARN') || line.includes('Warning')) div.className += ' warn';
    div.textContent = line;
    container.appendChild(div);
    container.scrollTop = container.scrollHeight;
}

async function loadLogs(taskId) {
    try {
        const res = await fetch(`/api/tasks/${taskId}/logs`);
        const data = await res.json();
        const container = document.getElementById('detail-logs');
        container.innerHTML = '';
        if (data.logs.length === 0) {
            container.innerHTML = '<div style="color:var(--text-secondary);">等待日志...</div>';
        } else {
            data.logs.forEach(line => appendLog(line));
        }
    } catch (e) {
        console.error('Load logs error:', e);
    }
}

async function viewOutputs() {
    if (!currentDetailTaskId) return;
    await loadOutputs(currentDetailTaskId);
}

async function loadOutputs(taskId) {
    try {
        const res = await fetch(`/api/tasks/${taskId}/outputs`);
        const data = await res.json();
        const container = document.getElementById('detail-outputs');

        if (!data.available) {
            container.innerHTML = '<div style="text-align:center;padding:20px;color:var(--text-secondary);">暂无输出</div>';
            return;
        }

        let html = '';
        if (data.previews && data.previews.length > 0) {
            html = '<div class="preview-gallery">';
            data.previews.forEach(p => {
                html += `<img src="${p.path}" alt="${p.filename}" title="${p.filename}">`;
            });
            html += '</div>';
        }

        html += `<div style="margin-top:12px;font-size:13px;color:var(--text-secondary);">
            共 ${data.num_images || 0} 张图像 | ${data.annotations || 0} 条标注
            ${data.train_images !== undefined ? `| 训练:${data.train_images} 验证:${data.val_images} 测试:${data.test_images}` : ''}
        </div>`;

        container.innerHTML = html;

        // Show stats
        if (data.profiles) {
            let profileHtml = '<div style="margin-top:8px;font-size:12px;">';
            for (const [k, v] of Object.entries(data.profiles)) {
                profileHtml += `<span class="badge-status badge-completed" style="margin-right:4px;">${k}: ${v}</span>`;
            }
            profileHtml += '</div>';
            container.innerHTML += profileHtml;
        }
    } catch (e) {
        console.error('Load outputs error:', e);
    }
}

// ── Create Task ──
async function createTask() {
    const modelSelect = document.getElementById('task-model');
    const modelPathInput = document.getElementById('task-model-path');
    const hdriSelect = document.getElementById('task-hdri');

    let modelPath = modelPathInput.value.trim();
    let modelName = '';

    if (modelPath) {
        modelName = modelPath.split('/').pop().split('\\').pop();
    } else if (modelSelect.value) {
        modelPath = modelSelect.value;
        modelName = modelSelect.options[modelSelect.selectedIndex].text;
    } else {
        alert('请先选择或输入一个 3D 模型');
        return;
    }

    const params = {
        model_name: modelName,
        model_path: modelPath,
        hdri_name: hdriSelect.value,
        hdri_path: document.getElementById('task-hdri-path').value.trim(),
        num_images: parseInt(document.getElementById('task-num').value) || 100,
        width: parseInt(document.getElementById('task-width').value) || 1920,
        height: parseInt(document.getElementById('task-height').value) || 1080,
        samples: parseInt(document.getElementById('task-samples').value) || 32,
        min_pixels: parseInt(document.getElementById('task-min-pixels').value) || 100,
        train_ratio: parseFloat(document.getElementById('task-train-ratio').value) || 0.8,
        val_ratio: parseFloat(document.getElementById('task-val-ratio').value) || 0.15,
        seed: parseInt(document.getElementById('task-seed').value) || 42,
        name: document.getElementById('task-name').value.trim() || '',
    };

    const btn = document.getElementById('btn-submit');
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner"></span> 提交中...';

    try {
        const res = await fetch('/api/tasks', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(params),
        });
        const task = await res.json();
        btn.disabled = false;
        btn.innerHTML = '<i class="bi-play-fill"></i> 开始生成';

        // Switch to task detail
        document.querySelector('[data-page="tasks"]').click();
        await loadTasks();
        showTaskDetail(task.id);
    } catch (e) {
        btn.disabled = false;
        btn.innerHTML = '<i class="bi-play-fill"></i> 开始生成';
        alert('创建任务失败: ' + e.message);
    }
}

function resetForm() {
    document.getElementById('task-num').value = '100';
    document.getElementById('task-samples').value = '32';
    document.getElementById('task-width').value = '1920';
    document.getElementById('task-height').value = '1080';
    document.getElementById('task-min-pixels').value = '100';
    document.getElementById('task-seed').value = '42';
    document.getElementById('task-train-ratio').value = '0.8';
    document.getElementById('task-val-ratio').value = '0.15';
    document.getElementById('task-name').value = '';
    document.getElementById('task-model-path').value = '';
    document.getElementById('task-hdri-path').value = '';
    updateEstimate();
}

function applyPreset(type) {
    if (type === 'quick') {
        document.getElementById('task-num').value = '50';
        document.getElementById('task-samples').value = '16';
        document.getElementById('task-width').value = '640';
        document.getElementById('task-height').value = '480';
        document.getElementById('task-min-pixels').value = '50';
    } else if (type === 'standard') {
        document.getElementById('task-num').value = '500';
        document.getElementById('task-samples').value = '32';
        document.getElementById('task-width').value = '1920';
        document.getElementById('task-height').value = '1080';
        document.getElementById('task-min-pixels').value = '100';
    } else if (type === 'quality') {
        document.getElementById('task-num').value = '200';
        document.getElementById('task-samples').value = '256';
        document.getElementById('task-width').value = '3840';
        document.getElementById('task-height').value = '2160';
        document.getElementById('task-min-pixels').value = '150';
    }
    updateEstimate();
}

function onModelChange() {
    const val = document.getElementById('task-model').value;
    if (val) document.getElementById('task-model-path').value = val;
    updateModelPreview();
    updateEstimate();
}

function onModelPathInput() {
    const val = document.getElementById('task-model-path').value.trim();
    if (val) {
        // Try to find matching option
        const sel = document.getElementById('task-model');
        for (let opt of sel.options) {
            if (opt.value === val) {
                sel.value = val;
                break;
            }
        }
    }
    updateModelPreview();
}

function updateModelPreview() {
    const path = document.getElementById('task-model-path').value ||
                 document.getElementById('task-model').value;
    const info = document.getElementById('model-info');
    const preview = document.getElementById('model-preview');

    if (path) {
        const name = path.split('/').pop().split('\\').pop();
        info.style.display = 'block';
        info.innerHTML = `
            <table>
                <tr><td style="color:var(--text-secondary);">文件</td><td>${name}</td></tr>
                <tr><td style="color:var(--text-secondary);">路径</td><td style="font-size:12px;word-break:break-all;">${path}</td></tr>
            </table>
        `;
        preview.innerHTML = '<i class="bi-check-circle" style="font-size:32px;color:var(--success);display:block;margin-bottom:8px;"></i> 模型已选择';
    } else {
        info.style.display = 'none';
        preview.innerHTML = '<i class="bi-image" style="font-size:48px;display:block;margin-bottom:12px;"></i> 选择模型后显示预览信息';
    }
    updateEstimate();
}

function updateEstimate() {
    const w = parseInt(document.getElementById('task-width').value) || 1920;
    const h = parseInt(document.getElementById('task-height').value) || 1080;
    const n = parseInt(document.getElementById('task-num').value) || 100;
    const s = parseInt(document.getElementById('task-samples').value) || 32;

    document.getElementById('est-resolution').textContent = `${w}×${h}`;
    document.getElementById('est-count').textContent = n;

    // Rough estimate: ~0.15s per frame at 32 samples with RTX 4090
    const baseTime = 0.15 * (s / 32) * (w * h / (1920 * 1080));
    const totalSeconds = baseTime * n;
    const mins = Math.round(totalSeconds / 60);
    const secs = Math.round(totalSeconds % 60);
    document.getElementById('est-time').textContent =
        mins > 0 ? `~${mins} 分 ${secs} 秒 (GPU)` : `~${secs} 秒 (GPU)`;
}

// ── Asset Management ──
async function loadModels() {
    try {
        const res = await fetch('/api/assets/models?source=local');
        const models = await res.json();
        const grid = document.getElementById('model-grid');

        if (models.length === 0) {
            grid.innerHTML = '<div style="text-align:center;padding:20px;color:var(--text-secondary);grid-column:1/-1;">暂无模型，请上传或从 Sketchfab 下载</div>';
            return;
        }

        grid.innerHTML = models.map(m => `
            <div class="asset-card" onclick="selectModel('${m.path}','${m.name}')">
                <div class="icon"><i class="bi-cpu"></i></div>
                <div class="name">${m.name}</div>
                <div class="meta">${m.format} · ${m.size_mb}MB</div>
            </div>
        `).join('') + '<div class="asset-card" onclick="showUploadModel()"><div class="icon"><i class="bi-plus-circle"></i></div><div class="name">上传模型</div><div class="meta">点击上传</div></div>';
    } catch (e) {
        console.error('Load models error:', e);
    }
}

function selectModel(path, name) {
    document.getElementById('task-model-path').value = path;
    const sel = document.getElementById('task-model');
    sel.value = path;
    updateModelPreview();

    // Highlight selected in grid
    document.querySelectorAll('.asset-card').forEach(c => c.classList.remove('selected'));
    event.currentTarget.classList.add('selected');

    // Switch to new task page
    document.querySelector('[data-page="new-task"]').click();
}

async function loadHdri() {
    try {
        const res = await fetch('/api/assets/hdri?source=local');
        const hdris = await res.json();
        const grid = document.getElementById('hdri-grid');

        if (hdris.length === 0) {
            grid.innerHTML = '<div style="text-align:center;padding:20px;color:var(--text-secondary);grid-column:1/-1;">暂无 HDRI，请从 Polyhaven 下载</div>';
            return;
        }

        grid.innerHTML = hdris.map(h => `
            <div class="asset-card" onclick="selectHdri('${h.name}')">
                <div class="icon"><i class="bi-sun"></i></div>
                <div class="name">${h.name}</div>
                <div class="meta">${h.resolution} · ${h.size_mb}MB</div>
            </div>
        `).join('');
    } catch (e) {
        console.error('Load HDRI error:', e);
    }
}

function selectHdri(name) {
    const sel = document.getElementById('task-hdri');
    // Check if this HDRI is in the dropdown
    for (let opt of sel.options) {
        if (opt.text.includes(name)) {
            sel.value = opt.value;
            break;
        }
    }
    document.querySelector('[data-page="new-task"]').click();
}

function populateModelSelect() {
    fetch('/api/assets/models?source=local')
        .then(r => r.json())
        .then(models => {
            const sel = document.getElementById('task-model');
            sel.innerHTML = '<option value="">-- 选择模型 --</option>' +
                models.map(m => `<option value="${m.path}">${m.name} (${m.format}, ${m.size_mb}MB)</option>`).join('');
        })
        .catch(() => {});
}

function showUploadModel() {
    document.getElementById('modal-upload').classList.add('show');
}

async function uploadModel() {
    const fileInput = document.getElementById('upload-file');
    if (!fileInput.files.length) {
        alert('请选择一个文件');
        return;
    }

    const formData = new FormData();
    formData.append('file', fileInput.files[0]);

    try {
        const res = await fetch('/api/assets/models/upload', {
            method: 'POST',
            body: formData,
        });
        const data = await res.json();
        alert('上传成功!');
        closeModal('modal-upload');
        loadModels();
        populateModelSelect();
    } catch (e) {
        alert('上传失败: ' + e.message);
    }
}

function showBrowseHdri() {
    document.getElementById('modal-browse-hdri').classList.add('show');
    searchPolyhaven();
}

async function searchPolyhaven() {
    try {
        const res = await fetch('/api/assets/hdri?source=polyhaven');
        const hdris = await res.json();
        const container = document.getElementById('hdri-search-results');
        const query = (document.getElementById('hdri-search').value || '').toLowerCase();

        const filtered = query
            ? hdris.filter(h => h.name.toLowerCase().includes(query))
            : hdris.slice(0, 50);

        if (filtered.length === 0) {
            container.innerHTML = '<div style="text-align:center;padding:20px;color:var(--text-secondary);">未找到匹配的 HDRI</div>';
            return;
        }

        container.innerHTML = `<div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;">${
            filtered.map(h => `
                <div class="asset-card" onclick="downloadHdri('${h.name}')">
                    <div class="icon"><i class="bi-cloud-sun"></i></div>
                    <div class="name" style="font-size:12px;">${h.name}</div>
                    <div class="meta">${(h.categories || []).join(', ')}</div>
                </div>
            `).join('')
        }</div>`;
    } catch (e) {
        console.error('Search Polyhaven error:', e);
    }
}

async function downloadHdri(name) {
    if (!confirm(`确定要下载 ${name} 吗？(约 30MB)`)) return;

    try {
        const res = await fetch('/api/assets/hdri/download', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name }),
        });
        const data = await res.json();
        if (data.status === 'downloaded') {
            alert('下载完成!');
            loadHdri();
            closeModal('modal-browse-hdri');
        } else {
            alert('下载失败');
        }
    } catch (e) {
        alert('下载失败: ' + e.message);
    }
}

// ── Settings ──
async function loadSettings() {
    try {
        const res = await fetch('/api/blender/info');
        const info = await res.json();
        if (info.available) {
            document.getElementById('settings-blender-path').value = info.path;
            document.getElementById('settings-gpu-info').innerHTML =
                `<div style="color:var(--success)">✅ GPU 可用: ${(info.gpu.devices || []).join(', ')}</div>`;
        } else {
            document.getElementById('settings-gpu-info').innerHTML = '<div style="color:var(--danger)">❌ Blender 未找到</div>';
        }
    } catch (e) {
        document.getElementById('settings-gpu-info').textContent = '连接失败';
    }
}

async function detectBlender() {
    document.getElementById('settings-gpu-info').textContent = '检测中...';
    await checkHealth();
    await loadSettings();
}

// ── Utilities ──
function statusText(status) {
    const map = {
        pending: '待处理',
        queued: '排队中',
        running: '运行中',
        completed: '已完成',
        failed: '失败',
        cancelled: '已取消',
    };
    return map[status] || status;
}

function formatTime(iso) {
    if (!iso) return '-';
    try {
        const d = new Date(iso);
        return d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
    } catch {
        return iso;
    }
}

function closeModal(id) {
    document.getElementById(id).classList.remove('show');
}

// Close modals on overlay click
document.querySelectorAll('.modal-overlay').forEach(m => {
    m.addEventListener('click', (e) => {
        if (e.target === m) m.classList.remove('show');
    });
});

// Update estimate on input changes
['task-num', 'task-width', 'task-height', 'task-samples'].forEach(id => {
    document.getElementById(id).addEventListener('input', updateEstimate);
});
