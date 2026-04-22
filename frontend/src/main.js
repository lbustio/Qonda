const API_BASE = '';

// DOM Elements
const envListEl = document.getElementById('env-list');
const packageListEl = document.getElementById('package-list');
const currentEnvNameEl = document.getElementById('current-env-name');
const envActionsEl = document.getElementById('env-actions');
const btnRefresh = document.getElementById('btn-refresh');
const btnNewEnv = document.getElementById('btn-new-env');
const modalNewEnv = document.getElementById('modal-new-env');
const btnCloseModal = document.getElementById('btn-close-modal');
const formNewEnv = document.getElementById('form-new-env');
const packageSearch = document.getElementById('package-search');
const btnRename = document.getElementById('btn-rename');
const btnDelete = document.getElementById('btn-delete');
const btnExportEnv = document.getElementById('btn-export-env');
const btnCancelExport = document.getElementById('btn-cancel-export');
const btnImportYaml = document.getElementById('btn-import-yaml');
const inputImportYaml = document.getElementById('input-import-yaml');
const btnImportXenv = document.getElementById('btn-import-xenv');
const btnCancelImportXenv = document.getElementById('btn-cancel-import-xenv');
const inputImportXenv = document.getElementById('input-import-xenv');

// Details Panel
const envDetailsPanel = document.getElementById('env-details-panel');
const detailPython = document.getElementById('detail-python');
const detailSize = document.getElementById('detail-size');
const detailPackages = document.getElementById('detail-packages');
const detailCreated = document.getElementById('detail-created');
const detailPath = document.getElementById('detail-path');
const detailLastUsed = document.getElementById('detail-last-used');
const detailPlatform = document.getElementById('detail-platform');
const detailChannels = document.getElementById('detail-channels');
const detailPythonPath = document.getElementById('detail-python-path');
const envDescription = document.getElementById('env-description');
const btnSaveDescription = document.getElementById('btn-save-description');

// New Env Modal Elements
const selectNewEnvPython = document.getElementById('new-env-python');

const mainView = document.getElementById('main-view');
const consoleContainer = document.getElementById('console-container');
const consoleBody = document.getElementById('console-body');
const btnClearConsole = document.getElementById('btn-clear-console');

// Toast
const toastContainer = document.getElementById('toast-container');

let allPackages = [];
let currentEnv = null;
let activeEnvRequestId = 0;
let packageSearchTimer = null;
let consoleHeightObserver = null;
let exportAbortController = null;
let currentExportJobId = null;
let importAbortController = null;
let currentImportJobId = null;

// Initialization
async function init() {
  resetConsole('Listo para operar...');
  syncConsoleHeightToDetails();
  await fetchEnvs();
  setupEventListeners();
  appendConsoleLine('Interfaz Qonda inicializada', 'success');
}

function showToast(message, type = 'info') {
  appendConsoleLine(message, type);
}

function appendConsoleLine(message, type = 'info', detail = '') {
  if (!consoleBody) return;

  const line = document.createElement('div');
  line.className = `console-line ${type}`;

  const timestamp = new Date().toLocaleTimeString([], {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit'
  });

  const timeEl = document.createElement('span');
  timeEl.className = 'console-time';
  timeEl.textContent = timestamp;

  const levelEl = document.createElement('span');
  levelEl.className = 'console-level';
  levelEl.textContent = consoleLevelLabel(type);

  const messageEl = document.createElement('span');
  messageEl.className = 'console-message';
  messageEl.textContent = message;

  line.append(timeEl, levelEl, messageEl);

  if (detail) {
    const detailEl = document.createElement('span');
    detailEl.className = 'console-detail';
    detailEl.textContent = detail;
    line.appendChild(detailEl);
  }

  consoleBody.appendChild(line);
  consoleBody.scrollTop = consoleBody.scrollHeight;
}

function consoleLevelLabel(type) {
  const labels = {
    system: 'SYS',
    info: 'INFO',
    step: 'STEP',
    success: 'OK',
    warning: 'WARN',
    error: 'ERR'
  };
  return labels[type] || 'LOG';
}

function resetConsole(message = 'Listo para operar...') {
  if (!consoleBody) return;
  consoleBody.innerHTML = '';
  appendConsoleLine(message, 'system');
}

function syncConsoleHeightToDetails() {
  if (!envDetailsPanel || !consoleContainer) return;

  const applyHeight = () => {
    const height = Math.ceil(envDetailsPanel.getBoundingClientRect().height);
    if (height > 0) {
      consoleContainer.style.setProperty('--details-panel-height', `${height}px`);
    }
  };

  applyHeight();

  if ('ResizeObserver' in window) {
    if (!consoleHeightObserver) {
      consoleHeightObserver = new ResizeObserver(applyHeight);
      consoleHeightObserver.observe(envDetailsPanel);
    }
  } else {
    window.addEventListener('resize', applyHeight);
  }
}

function setDetailsPlaceholder(value = '-') {
  detailPython.textContent = value;
  detailSize.textContent = value;
  detailPackages.textContent = value;
  detailCreated.textContent = value;
  detailPath.textContent = value;
  detailLastUsed.textContent = value;
  detailPlatform.textContent = value;
  detailChannels.textContent = value;
  detailPythonPath.textContent = value;
  envDescription.value = '';
}

function showDeleteConfirmation(envName, envSize, envPackages) {
  return new Promise((resolve) => {
    const modal = document.getElementById('modal-delete-confirmation');
    const btnCancel = document.getElementById('btn-delete-cancel');
    const btnConfirm = document.getElementById('btn-delete-confirm');
    const nameEl = document.getElementById('delete-modal-name');
    const detailsEl = document.getElementById('delete-modal-details');

    // Set content
    nameEl.textContent = envName;
    detailsEl.textContent = `Tamaño: ${envSize} | Paquetes: ${envPackages}`;

    // Clear any previous listeners
    const newBtnCancel = btnCancel.cloneNode(true);
    const newBtnConfirm = btnConfirm.cloneNode(true);
    btnCancel.parentNode.replaceChild(newBtnCancel, btnCancel);
    btnConfirm.parentNode.replaceChild(newBtnConfirm, btnConfirm);

    // Show modal
    modal.classList.add('active');

    // Setup listeners
    newBtnCancel.onclick = () => {
      modal.classList.remove('active');
      resolve(false);
    };

    newBtnConfirm.onclick = () => {
      modal.classList.remove('active');
      resolve(true);
    };

    // Close on background click
    modal.onclick = (e) => {
      if (e.target === modal) {
        modal.classList.remove('active');
        resolve(false);
      }
    };

    // Close on Escape key
    const handleEscape = (e) => {
      if (e.key === 'Escape') {
        document.removeEventListener('keydown', handleEscape);
        modal.classList.remove('active');
        resolve(false);
      }
    };
    document.addEventListener('keydown', handleEscape);
  });
}

function showDeleteLoading() {
  const confirmationContent = document.getElementById('delete-modal-confirmation-content');
  const loadingContent = document.getElementById('delete-modal-loading');
  
  if (confirmationContent) confirmationContent.style.display = 'none';
  if (loadingContent) loadingContent.classList.add('active');
}

function hideDeleteLoading() {
  const confirmationContent = document.getElementById('delete-modal-confirmation-content');
  const loadingContent = document.getElementById('delete-modal-loading');
  
  if (confirmationContent) confirmationContent.style.display = 'flex';
  if (loadingContent) loadingContent.classList.remove('active');
}


function setDetailsLoading(path = null) {
  const loaderSm = '<div class="loader loader-sm"></div>';
  detailPython.innerHTML = loaderSm;
  detailSize.innerHTML = loaderSm;
  detailPackages.innerHTML = loaderSm;
  detailCreated.innerHTML = loaderSm;
  detailPath.textContent = path || '-';
  detailLastUsed.innerHTML = loaderSm;
  detailPlatform.innerHTML = loaderSm;
  detailChannels.innerHTML = loaderSm;
  detailPythonPath.textContent = '-';
  envDescription.value = '';
}

function preparePackagesForSearch(packages) {
  return packages.map(pkg => ({
    ...pkg,
    _searchText: [
      pkg.name,
      pkg.version,
      pkg.build_string || pkg.build,
      pkg.channel
    ].filter(Boolean).join(' ').toLowerCase()
  }));
}

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, char => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;'
  }[char]));
}

async function fetchEnvs() {
  envListEl.innerHTML = '<div class="loader"></div>';
  appendConsoleLine('Buscando entornos Conda disponibles', 'step', 'GET /envs');
  try {
    const response = await fetch(`${API_BASE}/envs`);
    if (!response.ok) throw new Error(`GET /envs respondio ${response.status}`);
    const data = await response.json();
    renderEnvs(data.envs);
    appendConsoleLine(
      `Se encontraron ${data.envs?.length || 0} entornos`,
      'success',
      'Lista ordenada por nombre'
    );
  } catch (error) {
    console.error('Fetch envs error:', error);
    appendConsoleLine('No se pudo cargar la lista de entornos', 'error', error.message);
  }
}

function renderEnvs(envs) {
  envListEl.innerHTML = '';
  if (!envs || envs.length === 0) {
    envListEl.innerHTML = '<li>No hay entornos</li>';
    return;
  }

  const sortedEnvs = [...envs].sort((a, b) => {
    const nameA = getEnvName(a).toLowerCase();
    const nameB = getEnvName(b).toLowerCase();
    if (nameA === 'base') return -1;
    if (nameB === 'base') return 1;
    return nameA.localeCompare(nameB);
  });

  sortedEnvs.forEach(env => {
    const name = getEnvName(env);
    const path = typeof env === 'string' ? env : env.path;
    const li = document.createElement('li');
    li.textContent = name;
    li.dataset.name = name;
    if (path) li.title = path;
    if (path) li.dataset.path = path;
    if (currentEnv && currentEnv.name === name) li.classList.add('active');
    li.onclick = () => selectEnv(name, path);
    envListEl.appendChild(li);
  });
}

function getEnvName(env) {
  if (env && typeof env === 'object' && env.name) return env.name;
  return String(env).split(/[/\\]/).filter(Boolean).pop();
}

async function selectEnv(name, path = null) {
  const requestId = ++activeEnvRequestId;
  currentEnv = { name, path };
  currentEnvNameEl.textContent = name;
  envActionsEl.style.display = 'flex';
  mainView.style.display = 'block';
  requestAnimationFrame(syncConsoleHeightToDetails);
  resetConsole(`Seleccionando entorno "${name}"`);
  appendConsoleLine('Ruta detectada', 'info', path || 'Se resolvera por nombre en backend');
  appendConsoleLine('Limpiando panel de detalles', 'step');
  setDetailsPlaceholder();
  setDetailsLoading(path);
  allPackages = [];
  packageSearch.value = '';
  packageListEl.innerHTML = '<tr><td colspan="5"><div class="loader"></div><p style="text-align:center; color:var(--text-dim); font-size:0.8rem;">Consultando Conda...</p></td></tr>';
  
  document.querySelectorAll('#env-list li').forEach(li => {
    li.classList.toggle('active', li.dataset.name === name);
  });

  await Promise.all([
    fetchEnvDetails(name, path, requestId),
    fetchPackages(name, path, requestId),
    fetchEnvSize(name, path, requestId)
  ]);
  if (requestId !== activeEnvRequestId) return;
  appendConsoleLine(`Carga finalizada para "${name}"`, 'success');
}

function envQuery(path) {
  return path ? `?path=${encodeURIComponent(path)}` : '';
}

function selectedEnvQuery() {
  return envQuery(currentEnv?.path || null);
}

async function fetchEnvDetails(name, path = null, requestId = activeEnvRequestId) {
  appendConsoleLine('Leyendo metadatos del entorno', 'step', 'conda-meta/*.json');
  try {
    const response = await fetch(`${API_BASE}/envs/${encodeURIComponent(name)}/details${envQuery(path)}`);
    if (!response.ok) throw new Error(`GET /details respondio ${response.status}`);
    const data = await response.json();
    if (requestId !== activeEnvRequestId) return;
    detailPython.textContent = data.python_version || '-';
    detailSize.textContent = data.size || '-';
    detailPackages.textContent = data.package_count ?? '-';
    detailCreated.textContent = data.created || '-';
    detailPath.textContent = data.path || '-';
    detailLastUsed.textContent = data.last_used || '-';
    detailPlatform.textContent = data.platform || '-';
    detailChannels.textContent = data.channel_summary || '-';
    detailPythonPath.textContent = data.python_path || '-';
    envDescription.value = data.description || '';
    appendConsoleLine(
      'Metadatos cargados',
      'success',
      `Python ${data.python_version || '-'} | ${data.package_count ?? 0} paquetes | ${data.platform || '-'}`
    );
    appendConsoleLine('Ejecutable Python', 'info', data.python_path || 'No encontrado');
    appendConsoleLine('Canales detectados', 'info', data.channel_summary || 'Desconocido');
  } catch (error) {
    if (requestId !== activeEnvRequestId) return;
    detailPython.textContent = '-';
    detailSize.textContent = '-';
    detailPackages.textContent = '-';
    detailCreated.textContent = '-';
    detailPath.textContent = path || '-';
    detailLastUsed.textContent = '-';
    detailPlatform.textContent = '-';
    detailChannels.textContent = '-';
    detailPythonPath.textContent = '-';
    appendConsoleLine('Fallo la carga de metadatos del entorno', 'error', error.message);
  }
}

async function fetchEnvSize(name, path = null, requestId = activeEnvRequestId) {
  appendConsoleLine('Calculando tamano del entorno', 'step', 'Escaneo de archivos en segundo plano');
  try {
    const response = await fetch(`${API_BASE}/envs/${encodeURIComponent(name)}/details/size${envQuery(path)}`);
    if (!response.ok) throw new Error(`GET /details/size respondio ${response.status}`);
    const data = await response.json();
    if (requestId !== activeEnvRequestId) return;
    detailSize.textContent = data.size || '-';
    appendConsoleLine('Tamano calculado', 'success', data.size || '-');
  } catch (error) {
    if (requestId !== activeEnvRequestId) return;
    detailSize.textContent = 'No disponible';
    appendConsoleLine('Fallo el calculo de tamano', 'warning', error.message);
  }
}

async function fetchPackages(name, path = null, requestId = activeEnvRequestId) {
  appendConsoleLine('Leyendo lista de paquetes instalados', 'step', 'GET /packages');
  try {
    const response = await fetch(`${API_BASE}/envs/${encodeURIComponent(name)}/packages${envQuery(path)}`);
    if (!response.ok) throw new Error(`GET /packages respondio ${response.status}`);
    allPackages = preparePackagesForSearch(await response.json());
    if (requestId !== activeEnvRequestId) return;
    renderPackages(allPackages);
    appendConsoleLine(
      'Tabla de paquetes actualizada',
      'success',
      `${allPackages.length} entradas disponibles para filtrar`
    );
  } catch (error) {
    if (requestId !== activeEnvRequestId) return;
    appendConsoleLine('Fallo la carga de paquetes instalados', 'error', error.message);
    packageListEl.innerHTML = '<tr><td colspan="5" class="empty-state">Error al recuperar la lista</td></tr>';
  }
}

function renderPackages(packages) {
  packageListEl.innerHTML = '';
  if (!packages || packages.length === 0 || packages.error) {
    packageListEl.innerHTML = '<tr><td colspan="5" class="empty-state">No se encontraron paquetes</td></tr>';
    return;
  }

  const fragment = document.createDocumentFragment();
  packages.forEach(pkg => {
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td><strong>${pkg.name}</strong></td>
      <td><span class="badge">${pkg.version}</span></td>
      <td><code>${pkg.build_string || pkg.build}</code></td>
      <td>${pkg.channel}</td>
      <td>
        <div class="pkg-actions">
          <button class="btn-action delete" title="Eliminar">🗑️</button>
        </div>
      </td>
    `;
    tr.querySelector('.delete').onclick = () => removePackage(pkg.name);
    fragment.appendChild(tr);
  });
  packageListEl.appendChild(fragment);
}

async function removePackage(pkgName) {
  if (!confirm(`¿Eliminar ${pkgName}?`)) return;
  try {
    appendConsoleLine('Solicitando eliminacion de paquete', 'step', `${currentEnv.name}: ${pkgName}`);
    const response = await fetch(`${API_BASE}/envs/${encodeURIComponent(currentEnv.name)}/packages/${encodeURIComponent(pkgName)}${selectedEnvQuery()}`, { method: 'DELETE' });
    if (!response.ok) throw new Error(`DELETE /packages respondio ${response.status}`);
    appendConsoleLine('Paquete eliminado, recargando entorno', 'success', pkgName);
    await selectEnv(currentEnv.name, currentEnv.path);
  } catch (error) {
    appendConsoleLine('Fallo la eliminacion del paquete', 'error', error.message);
  }
}

async function exportCurrentEnv() {
  if (!currentEnv || exportAbortController) return;

  const filename = `${safeDownloadName(currentEnv.name)}.xenv`;

  exportAbortController = new AbortController();
  currentExportJobId = null;
  setExportInProgress(true);
  appendConsoleLine('Preparando job de exportacion', 'step', `${currentEnv.name} -> ${filename}`);
  appendConsoleLine('Ruta de origen confirmada', 'info', currentEnv.path || 'Ruta resuelta por backend');
  appendConsoleLine('El manifest incluira politica de restauracion, rebuild YAML y auditoria exacta', 'info', 'Importaciones cross-platform deberan reconstruirse desde YAML');

  try {
    const job = await startExportJob(currentEnv.name);
    currentExportJobId = job.job_id;
    appendConsoleLine('Job de exportacion iniciado', 'success', currentExportJobId);

    const completedJob = await watchExportJob(currentExportJobId);
    if (completedJob.status !== 'ready') {
      throw new Error(completedJob.error || `Job termino con estado ${completedJob.status}`);
    }

    appendConsoleLine('Descargando .xenv generado por backend', 'step', completedJob.filename || filename);
    const response = await fetch(
      `${API_BASE}/export-jobs/${encodeURIComponent(currentExportJobId)}/download`,
      { signal: exportAbortController.signal }
    );
    if (!response.ok) throw new Error(`GET /download respondio ${response.status}`);

    const envChecksum = response.headers.get('X-Qonda-Env-Zip-Sha256');
    const xenvChecksum = response.headers.get('X-Qonda-Xenv-Sha256');
    const fileCount = response.headers.get('X-Qonda-File-Count');
    const symlinkCount = response.headers.get('X-Qonda-Symlink-Count');
    const payloadComplete = response.headers.get('X-Qonda-Payload-Complete');
    const blob = await response.blob();

    appendConsoleLine('Archivo .xenv recibido desde backend', 'success', `${formatBytes(blob.size)} | ${fileCount || '?'} archivos`);
    if (envChecksum) appendConsoleLine('Checksum SHA-256 del environment.zip', 'info', envChecksum);
    if (xenvChecksum) appendConsoleLine('Checksum SHA-256 del .xenv', 'info', xenvChecksum);
    if (Number(symlinkCount) > 0) {
      appendConsoleLine('Enlaces simbolicos preservados en el payload', 'info', `${symlinkCount} entradas`);
    }
    if (payloadComplete === 'false') {
      appendConsoleLine('El snapshot fisico quedo incompleto', 'warning', 'El importador debera preferir rebuild.environment_yml');
    }

    const fileHandle = await chooseExportSaveLocation(filename);
    if (fileHandle) {
      appendConsoleLine('Guardando archivo en la ubicacion elegida', 'step', filename);
      const writable = await fileHandle.createWritable();
      await writable.write(blob);
      await writable.close();
      appendConsoleLine('Exportacion completada', 'success', filename);
    } else if (fileHandle === null) {
      downloadBlob(blob, filename);
      appendConsoleLine('Descarga del .xenv iniciada', 'success', filename);
    } else {
      appendConsoleLine('Guardado cancelado; usando descarga normal del navegador', 'warning', filename);
      downloadBlob(blob, filename);
      appendConsoleLine('Descarga del .xenv iniciada', 'success', filename);
    }
  } catch (error) {
    if (error.name === 'AbortError') {
      appendConsoleLine('Exportacion cancelada desde la interfaz', 'warning', currentEnv.name);
    } else {
      appendConsoleLine('Fallo la exportacion del entorno', 'error', error.message);
    }
  } finally {
    exportAbortController = null;
    currentExportJobId = null;
    setExportInProgress(false);
  }
}

async function startExportJob(name) {
  const response = await fetch(
    `${API_BASE}/envs/${encodeURIComponent(name)}/export-jobs${selectedEnvQuery()}`,
    {
      method: 'POST',
      signal: exportAbortController.signal
    }
  );
  if (!response.ok) throw new Error(`POST /export-jobs respondio ${response.status}`);
  return response.json();
}

async function watchExportJob(jobId) {
  let lastEventIndex = -1;
  while (true) {
    const response = await fetch(
      `${API_BASE}/export-jobs/${encodeURIComponent(jobId)}?after=${lastEventIndex}`,
      { signal: exportAbortController.signal }
    );
    if (!response.ok) throw new Error(`GET /export-jobs respondio ${response.status}`);

    const job = await response.json();
    for (const event of job.events || []) {
      appendConsoleLine(event.message, event.level || 'info', event.detail || '');
      lastEventIndex = Math.max(lastEventIndex, event.index);
    }

    if (['ready', 'error', 'cancelled'].includes(job.status)) {
      return job;
    }

    await sleep(850);
  }
}

function sleep(ms) {
  return new Promise(resolve => setTimeout(resolve, ms));
}

async function importXenvFile(file) {
  if (!file || importAbortController) return;

  importAbortController = new AbortController();
  currentImportJobId = null;
  setImportInProgress(true);
  resetConsole(`Importando paquete "${file.name}"`);
  appendConsoleLine('Politica de colisiones', 'info', 'No se sobrescribe: si existe, se renombra con sufijo -imported');
  appendConsoleLine('Subiendo .xenv al backend', 'step', `${file.name} | ${formatBytes(file.size)}`);

  try {
    const startResponse = await fetch(
      `${API_BASE}/xenv/import-jobs?filename=${encodeURIComponent(file.name)}&collision_policy=rename`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/octet-stream' },
        body: file,
        signal: importAbortController.signal
      }
    );
    if (!startResponse.ok) throw new Error(`POST /xenv/import-jobs respondio ${startResponse.status}`);

    const job = await startResponse.json();
    currentImportJobId = job.job_id;
    appendConsoleLine('Job de importacion iniciado', 'success', currentImportJobId);

    const completedJob = await watchImportJob(currentImportJobId);
    if (completedJob.status !== 'ready') {
      throw new Error(completedJob.error || `Job termino con estado ${completedJob.status}`);
    }

    const result = completedJob.result || {};
    appendConsoleLine('Entorno importado', 'success', `${result.target_name || '-'} | ${result.strategy || '-'}`);
    if (result.path) appendConsoleLine('Ruta del entorno importado', 'info', result.path);
    await fetchEnvs();
    if (result.target_name) await selectEnv(result.target_name, result.path || null);
  } catch (error) {
    if (error.name === 'AbortError') {
      appendConsoleLine('Importacion cancelada desde la interfaz', 'warning', file.name);
    } else {
      appendConsoleLine('Fallo la importacion .xenv', 'error', error.message);
    }
  } finally {
    importAbortController = null;
    currentImportJobId = null;
    setImportInProgress(false);
  }
}

async function watchImportJob(jobId) {
  let lastEventIndex = -1;
  while (true) {
    const response = await fetch(
      `${API_BASE}/import-jobs/${encodeURIComponent(jobId)}?after=${lastEventIndex}`,
      { signal: importAbortController.signal }
    );
    if (!response.ok) throw new Error(`GET /import-jobs respondio ${response.status}`);

    const job = await response.json();
    for (const event of job.events || []) {
      appendConsoleLine(event.message, event.level || 'info', event.detail || '');
      lastEventIndex = Math.max(lastEventIndex, event.index);
    }

    if (['ready', 'error', 'cancelled'].includes(job.status)) {
      return job;
    }

    await sleep(850);
  }
}

async function chooseExportSaveLocation(filename) {
  if (!('showSaveFilePicker' in window)) {
    appendConsoleLine('El navegador no permite escoger carpeta directamente', 'warning', 'Se usara la descarga normal del navegador');
    return null;
  }

  appendConsoleLine('Exportacion lista; solicitando ubicacion para guardar', 'step', filename);
  try {
    return await window.showSaveFilePicker({
      suggestedName: filename,
      types: [{
        description: 'Qonda Environment Export',
        accept: { 'application/octet-stream': ['.xenv'] }
      }]
    });
  } catch (error) {
    if (error.name === 'AbortError') return false;
    appendConsoleLine('No se pudo abrir el selector de guardado', 'warning', error.message);
    return null;
  }
}

function cancelExport() {
  if (!exportAbortController) return;
  appendConsoleLine('Cancelando solicitud de exportacion', 'warning', currentEnv?.name || '');
  if (currentExportJobId) {
    fetch(`${API_BASE}/export-jobs/${encodeURIComponent(currentExportJobId)}`, { method: 'DELETE' }).catch(() => {});
  }
  exportAbortController.abort();
}

function cancelImport() {
  if (!importAbortController) return;
  appendConsoleLine('Cancelando solicitud de importacion', 'warning', currentImportJobId || '');
  if (currentImportJobId) {
    fetch(`${API_BASE}/import-jobs/${encodeURIComponent(currentImportJobId)}`, { method: 'DELETE' }).catch(() => {});
  }
  importAbortController.abort();
}

function setExportInProgress(isExporting) {
  if (btnExportEnv) {
    btnExportEnv.disabled = isExporting;
    btnExportEnv.classList.toggle('spinning', isExporting);
  }
  if (btnCancelExport) {
    btnCancelExport.classList.toggle('is-hidden', !isExporting);
  }
}

function setImportInProgress(isImporting) {
  if (btnImportXenv) {
    btnImportXenv.disabled = isImporting;
    btnImportXenv.classList.toggle('spinning', isImporting);
  }
  if (btnCancelImportXenv) {
    btnCancelImportXenv.classList.toggle('is-hidden', !isImporting);
  }
}

function safeDownloadName(value) {
  const cleaned = String(value || 'environment').replace(/[^a-z0-9._-]+/gi, '_').replace(/^[._]+|[._]+$/g, '');
  return cleaned || 'environment';
}

function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

function formatBytes(size) {
  let value = Number(size) || 0;
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  for (const unit of units) {
    if (value < 1024 || unit === 'TB') {
      return unit === 'B' ? `${value} ${unit}` : `${value.toFixed(1)} ${unit}`;
    }
    value /= 1024;
  }
  return `${value.toFixed(1)} TB`;
}

function setupEventListeners() {
  btnRefresh.onclick = fetchEnvs;
  btnNewEnv.onclick = () => {
    modalNewEnv.classList.add('active');
  };
  btnCloseModal.onclick = () => modalNewEnv.classList.remove('active');

  if (btnClearConsole) btnClearConsole.onclick = () => resetConsole();
  if (btnExportEnv) btnExportEnv.onclick = exportCurrentEnv;
  if (btnCancelExport) btnCancelExport.onclick = cancelExport;

  btnSaveDescription.onclick = async () => {
    if (!currentEnv) return;
    appendConsoleLine('Guardando descripcion del entorno', 'step', currentEnv.name);
    try {
      const response = await fetch(`${API_BASE}/envs/${encodeURIComponent(currentEnv.name)}/description`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ description: envDescription.value })
      });
      if (!response.ok) throw new Error(`POST /description respondio ${response.status}`);
      appendConsoleLine('Descripcion guardada', 'success', currentEnv.name);
    } catch (error) {
      appendConsoleLine('Fallo al guardar la descripcion', 'error', error.message);
    }
  };

  formNewEnv.onsubmit = async (e) => {
    e.preventDefault();
    const name = document.getElementById('new-env-name').value;
    const python = selectNewEnvPython.value;
    const packages = [];
    
    formNewEnv.querySelector('button[type="submit"]').disabled = true;
    appendConsoleLine('Solicitando creacion de entorno', 'step', `${name} | Python ${python} | ${packages.length} paquetes`);
    try {
      const response = await fetch(`${API_BASE}/envs`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, python_version: python, packages })
      });
      if (response.ok) {
        modalNewEnv.classList.remove('active');
        appendConsoleLine('Entorno creado, refrescando lista', 'success', name);
        await fetchEnvs();
        selectEnv(name);
      } else {
        throw new Error(`POST /envs respondio ${response.status}`);
      }
    } catch (error) {
      appendConsoleLine('Fallo la creacion del entorno', 'error', error.message);
    } finally { formNewEnv.querySelector('button[type="submit"]').disabled = false; }
  };

  packageSearch.oninput = (e) => {
    const term = e.target.value.trim().toLowerCase();
    clearTimeout(packageSearchTimer);
    packageSearchTimer = setTimeout(() => {
      const startedAt = performance.now();
      const filteredPackages = term
        ? allPackages.filter(pkg => pkg._searchText.includes(term))
        : allPackages;
      renderPackages(filteredPackages);
      appendConsoleLine(
        'Filtro de paquetes aplicado',
        'info',
        `${filteredPackages.length}/${allPackages.length} coincidencias en ${Math.round(performance.now() - startedAt)} ms`
      );
    }, 120);
  };

  btnDelete.onclick = async () => {
    const confirmed = await showDeleteConfirmation(currentEnv.name, currentEnv.size, currentEnv.package_count);
    if (!confirmed) return;
    
    const envName = currentEnv.name;
    
    try {
      showDeleteLoading();
      appendConsoleLine('Solicitando eliminacion de entorno', 'step', envName);
      console.log(`[DELETE] Iniciando eliminación de: ${envName}`);
      
      const response = await fetch(`${API_BASE}/envs/${encodeURIComponent(envName)}`, { 
        method: 'DELETE'
      });
      
      console.log(`[DELETE] Response status: ${response.status}`);
      console.log(`[DELETE] Response ok: ${response.ok}`);
      
      let responseData;
      try {
        responseData = await response.json();
        console.log(`[DELETE] Response data:`, responseData);
      } catch (parseErr) {
        console.error(`[DELETE] Error parsing JSON:`, parseErr);
        responseData = {};
      }
      
      if (response.ok) {
        console.log(`[DELETE] ✓ Eliminación exitosa`);
        const modal = document.getElementById('modal-delete-confirmation');
        modal.classList.remove('active');
        hideDeleteLoading();
        
        appendConsoleLine('✓ Entorno eliminado correctamente', 'success', envName);
        appendConsoleLine('Refrescando lista de entornos...', 'step', '');
        console.log(`[DELETE] Refrescando lista...`);
        
        currentEnv = null;
        envActionsEl.style.display = 'none';
        currentEnvNameEl.textContent = 'Selecciona un entorno';
        setDetailsPlaceholder();
        packageListEl.innerHTML = '<tr><td colspan="5" class="empty-state">Selecciona un entorno para ver sus paquetes</td></tr>';
        
        await fetchEnvs();
        console.log(`[DELETE] ✓ Lista refrescada`);
      } else {
        const errorMsg = responseData?.detail || `HTTP ${response.status}`;
        console.error(`[DELETE] ✗ Error: ${errorMsg}`);
        throw new Error(`No se pudo eliminar: ${errorMsg}`);
      }
    } catch (error) {
      console.error(`[DELETE] ✗ Exception:`, error);
      const modal = document.getElementById('modal-delete-confirmation');
      modal.classList.remove('active');
      hideDeleteLoading();
      appendConsoleLine('✗ Fallo la eliminacion del entorno', 'error', error.message);
      appendConsoleLine('Abre la consola del navegador (F12) para ver detalles', 'info', '');
    }
  };

  btnImportYaml.onclick = () => inputImportYaml.click();
  if (btnImportXenv) btnImportXenv.onclick = () => inputImportXenv.click();
  if (btnCancelImportXenv) btnCancelImportXenv.onclick = cancelImport;

  if (inputImportXenv) {
    inputImportXenv.onchange = async (e) => {
      const file = e.target.files[0];
      if (!file) return;
      try {
        await importXenvFile(file);
      } finally {
        inputImportXenv.value = '';
      }
    };
  }

  inputImportYaml.onchange = async (e) => {
    const file = e.target.files[0];
    if (!file) return;

    const reader = new FileReader();
    reader.onload = async (event) => {
      const yaml_content = event.target.result;
      
      appendConsoleLine('Importando entorno desde YAML', 'step', file.name);
      try {
        const response = await fetch(`${API_BASE}/envs/import-yaml`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ yaml_content })
        });
        
        if (response.ok) {
          appendConsoleLine('Entorno importado con exito', 'success', file.name);
          await fetchEnvs();
        } else {
          const errorData = await response.json();
          appendConsoleLine('Fallo al importar YAML', 'error', errorData.detail || `HTTP ${response.status}`);
        }
      } catch (error) {
        appendConsoleLine('Error de conexion importando YAML', 'error', error.message);
      } finally {
        inputImportYaml.value = ''; // Reset input
      }
    };
    reader.readAsText(file);
  };
}

init();
