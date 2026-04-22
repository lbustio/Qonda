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
const modalRenameEnv = document.getElementById('modal-rename-env');
const btnCloseRenameModal = document.getElementById('btn-close-rename-modal');
const formRenameEnv = document.getElementById('form-rename-env');
const modalCloneEnv = document.getElementById('modal-clone-env');
const btnCloseCloneModal = document.getElementById('btn-close-clone-modal');
const formCloneEnv = document.getElementById('form-clone-env');
const btnClone = document.getElementById('btn-clone');
const installPackageInput = document.getElementById('install-package-input');
const btnInstallPackage = document.getElementById('btn-install-package');

// Auth DOM
const modalLogin = document.getElementById('modal-login');
const formLogin = document.getElementById('form-login');
const loginError = document.getElementById('login-error');
const modalSettings = document.getElementById('modal-settings');
const formSettings = document.getElementById('form-settings');
const btnShowSettings = document.getElementById('btn-show-settings');
const btnCloseSettings = document.getElementById('btn-close-settings');
const btnLogout = document.getElementById('btn-logout');

// Search DOM
const btnSearchPackage = document.getElementById('btn-search-package');
const modalSearchResults = document.getElementById('modal-search-results');
const btnCloseSearchResults = document.getElementById('btn-close-search-results');
const searchResultsBody = document.getElementById('search-results-body');
const searchNoResults = document.getElementById('search-no-results');
const searchLoading = document.getElementById('search-loading');

let authToken = localStorage.getItem('qonda_token');
let currentUsername = null;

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
let loginHandlerInstalled = false;

// --- API Helpers ---
async function apiFetch(url, options = {}) {
  const headers = options.headers || {};
  if (authToken) {
    headers['Authorization'] = `Bearer ${authToken}`;
  }
  
  const response = await fetch(url, { ...options, headers });
  
  if (response.status === 401 && !url.includes('/login')) {
    // Session expired or invalid
    logout();
    throw new Error('Sesion expirada');
  }
  
  return response;
}

function installLoginHandler() {
  if (!formLogin || loginHandlerInstalled) return;
  loginHandlerInstalled = true;
  if (window.qondaFallbackLogin) {
    formLogin.removeEventListener('submit', window.qondaFallbackLogin);
  }

  formLogin.onsubmit = async (e) => {
    e.preventDefault();
    console.log('[FRONT] Intento de login enviado...');
    const username = document.getElementById('login-username').value;
    const password = document.getElementById('login-password').value;
    const submitButton = formLogin.querySelector('button[type="submit"]');
    const originalButtonText = submitButton.textContent;

    loginError.style.display = 'none';
    submitButton.disabled = true;
    submitButton.textContent = 'Accediendo...';
    const formData = new FormData();
    formData.append('username', username);
    formData.append('password', password);

    try {
      const response = await fetch(`${API_BASE}/login`, {
        method: 'POST',
        body: formData
      });

      if (!response.ok) {
        let message = 'Fallo en la autenticacion';
        try {
          const err = await response.json();
          message = err.detail || message;
        } catch {
          message = `Login respondio ${response.status}`;
        }
        throw new Error(message);
      }

      const data = await response.json();
      console.log('[FRONT] Token recibido, guardando...');
      authToken = data.access_token;
      localStorage.setItem('qonda_token', authToken);
      modalLogin.classList.remove('active');
      await checkAuth();
    } catch (error) {
      console.error('[FRONT] Error login:', error);
      loginError.textContent = error.message || 'No se pudo conectar con el backend';
      loginError.style.display = 'block';
    } finally {
      submitButton.disabled = false;
      submitButton.textContent = originalButtonText;
    }
  };
}

// Initialization
async function init() {
  installLoginHandler();
  resetConsole('Listo para operar...');
  syncConsoleHeightToDetails();
  setupEventListeners();
  await checkAuth(); // Esto disparará fetchEnvs si ya hay token
  appendConsoleLine('Interfaz Qonda! inicializada', 'success');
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
    const response = await apiFetch(`${API_BASE}/envs`);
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
    const response = await apiFetch(`${API_BASE}/envs/${encodeURIComponent(name)}/details${envQuery(path)}`);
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
    const response = await apiFetch(`${API_BASE}/envs/${encodeURIComponent(name)}/details/size${envQuery(path)}`);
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
    const response = await apiFetch(`${API_BASE}/envs/${encodeURIComponent(name)}/packages${envQuery(path)}`);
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
    const response = await apiFetch(`${API_BASE}/envs/${encodeURIComponent(currentEnv.name)}/packages/${encodeURIComponent(pkgName)}${selectedEnvQuery()}`, { method: 'DELETE' });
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
    const response = await apiFetch(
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
  const response = await apiFetch(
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
    const response = await apiFetch(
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
    const startResponse = await apiFetch(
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
    const response = await apiFetch(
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

async function watchCreateJob(jobId) {
  let lastEventIndex = -1;
  while (true) {
    const response = await apiFetch(
      `${API_BASE}/create-jobs/${encodeURIComponent(jobId)}?after=${lastEventIndex}`
    );
    if (!response.ok) throw new Error(`GET /create-jobs respondio ${response.status}`);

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

async function watchRenameJob(jobId) {
  let lastEventIndex = -1;
  while (true) {
    const response = await apiFetch(
      `${API_BASE}/rename-jobs/${encodeURIComponent(jobId)}?after=${lastEventIndex}`
    );
    if (!response.ok) throw new Error(`GET /rename-jobs respondio ${response.status}`);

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

async function watchInstallJob(jobId) {
  let lastEventIndex = -1;
  while (true) {
    const response = await apiFetch(
      `${API_BASE}/install-jobs/${encodeURIComponent(jobId)}?after=${lastEventIndex}`
    );
    if (!response.ok) throw new Error(`GET /install-jobs respondio ${response.status}`);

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

async function watchCloneJob(jobId) {
  let lastEventIndex = -1;
  while (true) {
    const response = await apiFetch(
      `${API_BASE}/clone-jobs/${encodeURIComponent(jobId)}?after=${lastEventIndex}`
    );
    if (!response.ok) throw new Error(`GET /clone-jobs respondio ${response.status}`);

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
        description: 'Qonda! Environment Export',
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
    apiFetch(`${API_BASE}/export-jobs/${encodeURIComponent(currentExportJobId)}`, { method: 'DELETE' }).catch(() => {});
  }
  exportAbortController.abort();
}

function cancelImport() {
  if (!importAbortController) return;
  appendConsoleLine('Cancelando solicitud de importacion', 'warning', currentImportJobId || '');
  if (currentImportJobId) {
    apiFetch(`${API_BASE}/import-jobs/${encodeURIComponent(currentImportJobId)}`, { method: 'DELETE' }).catch(() => {});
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

  btnRename.onclick = () => {
    if (!currentEnv) return;
    document.getElementById('rename-env-new-name').value = currentEnv.name;
    modalRenameEnv.classList.add('active');
  };
  btnCloseRenameModal.onclick = () => modalRenameEnv.classList.remove('active');

  btnClone.onclick = () => {
    if (!currentEnv) return;
    document.getElementById('clone-env-new-name').value = `${currentEnv.name}-copy`;
    modalCloneEnv.classList.add('active');
  };
  btnCloseCloneModal.onclick = () => modalCloneEnv.classList.remove('active');

  if (btnClearConsole) btnClearConsole.onclick = () => resetConsole();
  if (btnExportEnv) btnExportEnv.onclick = exportCurrentEnv;
  if (btnCancelExport) btnCancelExport.onclick = cancelExport;

  btnSaveDescription.onclick = async () => {
    if (!currentEnv) return;
    appendConsoleLine('Guardando descripcion del entorno', 'step', currentEnv.name);
    try {
      const response = await apiFetch(`${API_BASE}/envs/${encodeURIComponent(currentEnv.name)}/description`, {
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
    appendConsoleLine('Preparando job de creacion de entorno', 'step', `${name} | Python ${python}`);
    try {
      const response = await apiFetch(`${API_BASE}/envs`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, python_version: python, packages })
      });
      if (!response.ok) throw new Error(`POST /envs respondio ${response.status}`);
      
      const job = await response.json();
      appendConsoleLine('Job de creacion iniciado', 'success', job.job_id);
      modalNewEnv.classList.remove('active');
      
      const completedJob = await watchCreateJob(job.job_id);
      if (completedJob.status === 'ready') {
        appendConsoleLine('Entorno creado con exito', 'success', name);
        await fetchEnvs();
        selectEnv(name);
      } else {
        throw new Error(completedJob.error || `Job finalizo con estado ${completedJob.status}`);
      }
    } catch (error) {
      appendConsoleLine('Fallo la creacion del entorno', 'error', error.message);
    } finally { formNewEnv.querySelector('button[type="submit"]').disabled = false; }
  };

  formRenameEnv.onsubmit = async (e) => {
    e.preventDefault();
    if (!currentEnv) return;
    const oldName = currentEnv.name;
    const newName = document.getElementById('rename-env-new-name').value;
    
    formRenameEnv.querySelector('button[type="submit"]').disabled = true;
    appendConsoleLine('Preparando job de renombrado', 'step', `${oldName} -> ${newName}`);
    try {
      const response = await apiFetch(`${API_BASE}/envs/${encodeURIComponent(oldName)}/rename`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ new_name: newName })
      });
      if (!response.ok) throw new Error(`POST /rename respondio ${response.status}`);
      
      const job = await response.json();
      appendConsoleLine('Job de renombrado iniciado', 'success', job.job_id);
      modalRenameEnv.classList.remove('active');
      
      const completedJob = await watchRenameJob(job.job_id);
      if (completedJob.status === 'ready') {
        appendConsoleLine('Entorno renombrado con exito', 'success', newName);
        await fetchEnvs();
        selectEnv(newName);
      } else {
        throw new Error(completedJob.error || `Job finalizo con estado ${completedJob.status}`);
      }
    } catch (error) {
      appendConsoleLine('Fallo el renombrado del entorno', 'error', error.message);
    } finally { formRenameEnv.querySelector('button[type="submit"]').disabled = false; }
  };

  formCloneEnv.onsubmit = async (e) => {
    e.preventDefault();
    if (!currentEnv) return;
    const oldName = currentEnv.name;
    const newName = document.getElementById('clone-env-new-name').value;
    
    formCloneEnv.querySelector('button[type="submit"]').disabled = true;
    appendConsoleLine('Preparando job de clonacion', 'step', `${oldName} -> ${newName}`);
    try {
      const response = await apiFetch(`${API_BASE}/envs/${encodeURIComponent(oldName)}/clone`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ new_name: newName })
      });
      if (!response.ok) throw new Error(`POST /clone respondio ${response.status}`);
      
      const job = await response.json();
      appendConsoleLine('Job de clonacion iniciado', 'success', job.job_id);
      modalCloneEnv.classList.remove('active');
      
      const completedJob = await watchCloneJob(job.job_id);
      if (completedJob.status === 'ready') {
        appendConsoleLine('Entorno clonado con exito', 'success', newName);
        await fetchEnvs();
        selectEnv(newName);
      } else {
        throw new Error(completedJob.error || `Job finalizo con estado ${completedJob.status}`);
      }
    } catch (error) {
      appendConsoleLine('Fallo la clonacion del entorno', 'error', error.message);
    } finally { formCloneEnv.querySelector('button[type="submit"]').disabled = false; }
  };

  btnInstallPackage.onclick = async () => {
    if (!currentEnv) return;
    const input = installPackageInput.value.trim();
    if (!input) return;

    const packages = input.split(/\s+/).filter(Boolean);
    if (packages.length === 0) return;

    btnInstallPackage.disabled = true;
    appendConsoleLine('Preparando job de instalacion', 'step', `${currentEnv.name}: ${packages.join(', ')}`);
    try {
      const response = await apiFetch(`${API_BASE}/envs/${encodeURIComponent(currentEnv.name)}/packages`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ packages })
      });
      if (!response.ok) throw new Error(`POST /packages respondio ${response.status}`);
      
      const job = await response.json();
      appendConsoleLine('Job de instalacion iniciado', 'success', job.job_id);
      installPackageInput.value = '';
      
      const completedJob = await watchInstallJob(job.job_id);
      if (completedJob.status === 'ready') {
        appendConsoleLine('Paquetes instalados con exito', 'success', currentEnv.name);
        await selectEnv(currentEnv.name, currentEnv.path);
      } else {
        throw new Error(completedJob.error || `Job finalizo con estado ${completedJob.status}`);
      }
    } catch (error) {
      appendConsoleLine('Fallo la instalacion de paquetes', 'error', error.message);
    } finally { btnInstallPackage.disabled = false; }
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
      
      const response = await apiFetch(`${API_BASE}/envs/${encodeURIComponent(envName)}`, { 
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

  if (inputImportYaml) {
    inputImportYaml.onchange = async (e) => {
      const file = e.target.files[0];
      if (!file) return;

      const reader = new FileReader();
      reader.onload = async (event) => {
        const yaml_content = event.target.result;
        
        appendConsoleLine('Importando entorno desde YAML', 'step', file.name);
        try {
          const response = await apiFetch(`${API_BASE}/envs/import-yaml`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ yaml_content })
          });
          
          if (!response.ok) {
            const errorData = await response.json();
            throw new Error(errorData.detail || `HTTP ${response.status}`);
          }

          const job = await response.json();
          appendConsoleLine('Job de importacion YAML iniciado', 'success', job.job_id);
          
          const completedJob = await watchCreateJob(job.job_id);
          if (completedJob.status === 'ready') {
            appendConsoleLine('Entorno importado con exito', 'success', file.name);
            await fetchEnvs();
          } else {
            throw new Error(completedJob.error || `Job finalizo con estado ${completedJob.status}`);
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

  if (btnShowSettings) {
    btnShowSettings.onclick = async () => {
      document.getElementById('settings-username').value = currentUsername || 'admin';
      document.getElementById('settings-new-password').value = '';
      document.getElementById('settings-confirm-password').value = '';
      document.getElementById('settings-current-password').value = '';
      document.getElementById('settings-error').style.display = 'none';
      document.getElementById('settings-success').style.display = 'none';
      modalSettings.classList.add('active');
    };
  }

  if (btnCloseSettings) btnCloseSettings.onclick = () => modalSettings.classList.remove('active');

  if (formSettings) {
    formSettings.onsubmit = async (e) => {
      e.preventDefault();
      const newUsername = document.getElementById('settings-username').value;
      const newPassword = document.getElementById('settings-new-password').value;
      const confirmPassword = document.getElementById('settings-confirm-password').value;
      const currentPassword = document.getElementById('settings-current-password').value;

      if (newPassword && newPassword !== confirmPassword) {
        const err = document.getElementById('settings-error');
        err.textContent = 'Las nuevas contrasenas no coinciden';
        err.style.display = 'block';
        return;
      }

      try {
        const response = await apiFetch(`${API_BASE}/auth/update`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            new_username: newUsername,
            new_password: newPassword || null,
            current_password: currentPassword
          })
        });

        if (!response.ok) {
          const errData = await response.json();
          throw new Error(errData.detail || 'Fallo al actualizar perfil');
        }

        document.getElementById('settings-success').textContent = 'Perfil actualizado. Si cambiaste usuario, inicia sesion de nuevo.';
        document.getElementById('settings-success').style.display = 'block';
        
        if (newUsername !== currentUsername) {
          setTimeout(logout, 2000);
        } else {
          setTimeout(() => modalSettings.classList.remove('active'), 2000);
        }
      } catch (error) {
        const err = document.getElementById('settings-error');
        err.textContent = error.message;
        err.style.display = 'block';
      }
    };
  }

  if (btnLogout) btnLogout.onclick = logout;

  // --- Online Search Handlers ---
  if (btnSearchPackage) {
    btnSearchPackage.onclick = async () => {
      const query = installPackageInput.value.trim();
      if (!query || query.length < 2) {
        appendConsoleLine('Escribe al menos 2 caracteres para buscar', 'warning');
        return;
      }

      btnSearchPackage.disabled = true;
      if (modalSearchResults) modalSearchResults.classList.add('active');
      if (searchResultsBody) searchResultsBody.innerHTML = '';
      if (searchNoResults) searchNoResults.style.display = 'none';
      if (searchLoading) searchLoading.style.display = 'flex';
      appendConsoleLine('Buscando paquetes online...', 'step', query);
      try {
        const response = await apiFetch(`${API_BASE}/packages/search?q=${encodeURIComponent(query)}`);
        if (!response.ok) throw new Error(`GET /packages/search respondio ${response.status}`);
        
        const data = await response.json();
        renderSearchResults(data.results);
        appendConsoleLine('Busqueda online completada', 'success');
      } catch (error) {
        appendConsoleLine('Fallo la busqueda online', 'error', error.message);
        if (searchNoResults) {
          searchNoResults.textContent = `No se pudo completar la busqueda: ${error.message}`;
          searchNoResults.style.display = 'block';
        }
      } finally {
        btnSearchPackage.disabled = false;
        if (searchLoading) searchLoading.style.display = 'none';
      }
    };
  }

  if (btnCloseSearchResults) btnCloseSearchResults.onclick = () => modalSearchResults.classList.remove('active');
}

function renderSearchResults(results) {
  searchResultsBody.innerHTML = '';
  if (searchLoading) searchLoading.style.display = 'none';
  const pkgNames = Object.keys(results || {});
  
  if (pkgNames.length === 0) {
    searchNoResults.textContent = 'No se encontraron paquetes que coincidan con la busqueda.';
    searchNoResults.style.display = 'block';
    return;
  }
  searchNoResults.style.display = 'none';

  pkgNames.forEach(name => {
    const pkg = latestPackageResult(results[name]);
    if (!pkg) return;

    const tr = document.createElement('tr');
    const platform = pkg.platform && pkg.platform !== 'null' ? pkg.platform : '-';
    tr.innerHTML = `
      <td style="color: var(--primary); font-weight: 500;">${pkg.name}</td>
      <td>${pkg.version}</td>
      <td style="font-size: 0.8rem; color: var(--text-dim);">${pkg.channel}</td>
      <td style="font-size: 0.8rem;">${platform}</td>
      <td>
        <button class="btn-primary btn-sm btn-install-from-search" 
                data-pkg="${pkg.name}==${pkg.version}">Instalar</button>
      </td>
    `;
    searchResultsBody.appendChild(tr);
  });

  // Add event listeners to new buttons
  document.querySelectorAll('.btn-install-from-search').forEach(btn => {
    btn.onclick = async (e) => {
      const pkgSpec = e.target.getAttribute('data-pkg');
      modalSearchResults.classList.remove('active');
      installPackageInput.value = pkgSpec;
      btnInstallPackage.click();
    };
  });
}

function latestPackageResult(packages = []) {
  const unique = new Map();
  for (const pkg of packages) {
    const key = [
      pkg.name || '',
      pkg.version || '',
      pkg.channel || '',
      pkg.platform || ''
    ].join('|');
    if (!unique.has(key)) {
      unique.set(key, pkg);
    }
  }
  const uniquePackages = Array.from(unique.values());
  return uniquePackages[uniquePackages.length - 1] || null;
}

async function checkAuth() {
  if (!authToken) {
    modalLogin.classList.add('active');
    return;
  }
  try {
    const response = await apiFetch(`${API_BASE}/auth/me`);
    if (response.ok) {
      const data = await response.json();
      currentUsername = data.username;
      modalLogin.classList.remove('active');
      await fetchEnvs();
    } else {
      logout();
    }
  } catch (error) {
    logout();
  }
}

function logout() {
  authToken = null;
  localStorage.removeItem('qonda_token');
  modalLogin.classList.add('active');
  resetAppState();
}

function resetAppState() {
  currentEnv = null;
  allPackages = [];
  activeEnvRequestId++;
  envActionsEl.style.display = 'none';
  currentEnvNameEl.textContent = 'Selecciona un entorno';
  mainView.style.display = 'none';
  envListEl.innerHTML = '';
  setDetailsPlaceholder();
  packageListEl.innerHTML = '<tr><td colspan="5" class="empty-state">Selecciona un entorno para ver sus paquetes</td></tr>';
}

init();
