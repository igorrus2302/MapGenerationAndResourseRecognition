// Source-level interaction checks. DOM doubles do not validate visual layout.
// Run after main.py --batch or after collection: node tests/test_viewer_ui.cjs output/map/map_view.html
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const html = fs.readFileSync(process.argv[2] || 'output/map/map_view.html', 'utf8');
const scripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(match => match[1]);
assert.equal(scripts.length, 1);
assert.match(html, /<header>\s*<h1>Геологическая разведка<\/h1>\s*<\/header>/);
assert.doesNotMatch(html, /\bheaderStats\b|class="brand-mark"/);
// The atlas theme preserves the five-step workspace.
const style = html.match(/<style>([\s\S]*?)<\/style>/)[1];
assert.match(style, /#mineralResultsMetrics\s*\{[^}]*grid-template-columns:\s*repeat\(3, minmax\(0, 1fr\)\)/);
assert.match(style, /\.workspace-tabs\s*\{[^}]*grid-template-columns:\s*repeat\(5, minmax\(0, 1fr\)\)/);
assert.match(style, /\.workspace-tab\[aria-selected="true"\]\s*\{[^}]*border-top-color:\s*var\(--highlight\)/);
assert.match(style, /\.workspace-page\s*\{[^}]*overflow:\s*auto/);
assert.match(style, /#preliminaryPanel\s*\{[^}]*display:\s*flex;[^}]*flex-direction:\s*column;/);
assert.match(style, /#preliminaryEmpty\s*\{[^}]*margin:\s*auto;/);
assert.match(style, /\.expedition-grid\s*\{[^}]*grid-template-columns:\s*minmax\(0, 1fr\)/);
assert.match(style, /\.workspace-tabs\s*\{[^}]*grid-template-columns:\s*repeat\(3, minmax\(0, 1fr\)\)/);
assert.match(style, /\.workspace-tabs\s*\{[^}]*grid-template-columns:\s*repeat\(2, minmax\(0, 1fr\)\)/);

class Element {
  constructor(attributes = {}) {
    this.attributes = attributes;
    this.dataset = Object.fromEntries(Object.entries(attributes).filter(([key]) => key.startsWith('data-')).map(([key, value]) => [key.slice(5), value]));
    this.value = attributes.value || '';
    this.style = {};
    this.children = [];
    this.listeners = {};
    const classes = new Set((attributes.class || '').split(/\s+/));
    this.classList = {
      contains: value => classes.has(value),
      add: value => classes.add(value),
      remove: value => classes.delete(value),
      toggle: (value, force) => {
        const enabled = force === undefined ? !classes.has(value) : force;
        if (enabled) classes.add(value); else classes.delete(value);
      },
    };
  }
  set innerHTML(value) {
    this.markup = value;
    this.children = [];
    const option = value.match(/<option value="([^"]*)"/);
    if (option) this.value = option[1];
  }
  get innerHTML() { return this.markup || ''; }
  addEventListener(name, callback) { (this.listeners[name] ||= []).push(callback); }
  fire(name, event = {}) { return (this.listeners[name] || []).map(callback => callback({preventDefault() {}, ...event})); }
  click() { this.fire('click'); }
  setAttribute(name, value) { this.attributes[name] = value; }
  appendChild(child) { this.children.push(child); }
  querySelector() { return new Element(); }
  getContext() { return new Proxy({createLinearGradient: () => ({addColorStop() {}})}, {get: (target, key) => target[key] ?? (() => {})}); }
  getBoundingClientRect() { return {width: 0, height: 0}; }
  focus() {}
}

const nodes = new Map();
const all = [];
for (const match of html.matchAll(/<([a-z][\w-]*)\b([^>]*)>/g)) {
  const attrs = Object.fromEntries([...match[2].matchAll(/([\w-]+)="([^"]*)"/g)].map(attribute => [attribute[1], attribute[2]]));
  if (!attrs.id && !attrs['data-workspace']) continue;
  const node = new Element(attrs);
  all.push(node);
  if (attrs.id) nodes.set(attrs.id, node);
}
for (const match of html.matchAll(/<select\b([^>]*)>([\s\S]*?)<\/select>/g)) {
  const id = match[1].match(/id="([^"]*)"/)[1];
  nodes.get(id).innerHTML = match[2];
}
const get = id => {
  assert.ok(nodes.has(id), `Missing element #${id}`);
  return nodes.get(id);
};
assert.deepEqual(all.filter(node => node.classList.contains('workspace-tab')).map(node => node.dataset.workspace),
  ['truth', 'preliminary', 'expedition', 'recognized', 'minerals']);
assert.equal(nodes.has('tab-similarity'), false);
assert.equal(nodes.has('similarityPanel'), false);
assert.equal(nodes.has('mineralAnomaliesSummary'), false);
assert.equal(nodes.has('mineralAnomalyList'), false);
assert.equal(nodes.has('mineralDepositEstimates'), false);
assert.match(html, /<h3>Перспективные участки без прямого подтверждения<\/h3>\s*<div class="table-scroll">/);
assert.match(html, /<h3>Выделенные рудные зоны<\/h3><select[^>]*>[\s\S]*?<\/select><\/div>\s*<div id="mineralZoneList"/);
assert.doesNotMatch(html, /<h3[^>]*>Оценка объёма и массы залежей<\/h3>/);
assert.doesNotMatch(html, /<h3[^>]*>Отдельные аномалии<\/h3>/);
function clickMapPoint(map, attribute, identifier) {
  get(map).fire('click', {target: {closest: selector => selector === `[data-${attribute}]` ? {dataset: {[attribute]: identifier}} : null}});
}
const blobs = [];
const location = {hash: ''};
const context = vm.createContext({
  document: {
    getElementById: get,
    createElement: () => new Element(),
    querySelectorAll: selector => all.filter(node => selector === '.workspace-tab' ? node.classList.contains('workspace-tab') : node.dataset.workspace),
  },
  window: {devicePixelRatio: 1, addEventListener() {}},
  location,
  history: {replaceState(_state, _title, hash) { location.hash = hash; }},
  requestAnimationFrame() {},
  ResizeObserver: class { observe() {} },
  Blob,
  atob,
  btoa,
  URL: {createObjectURL(blob) { blobs.push(blob); return `blob:${blobs.length}`; }, revokeObjectURL() {}},
  setTimeout() {},
});
new vm.Script(scripts[0]).runInContext(context);
const mapDimensions = vm.runInContext('MAP_DATA.dimensions', context);
assert.equal(get('mapLength').textContent, `${mapDimensions.height_m} м`);
assert.equal(get('mapWidth').textContent, `${mapDimensions.width_m} м`);
assert.equal(get('mapHeight').textContent, `${mapDimensions.depth_m} м`);
assert.match(html, /<div class="map-dimensions map-seed"><span>Seed<\/span><strong id="seedValue"><\/strong><\/div>/);
assert.equal(get('seedValue').textContent, vm.runInContext('MAP_SEED_TEXT', context));
assert.doesNotMatch(html, /class="status-pill"/);
const observations = vm.runInContext('OBSERVATION_DATA', context);
const preliminaryPlan = vm.runInContext('PRELIMINARY_PLAN', context);
const modeOptions = [...get('modeSelect').innerHTML.matchAll(/<option value="([^"]+)"/g)].map(match => match[1]);
assert.deepEqual(modeOptions, ['3d', 'vertical-x', 'vertical-y', 'horizontal']);
assert.equal(nodes.has('truthMagneticOption'), false);
assert.equal(nodes.has('truthGammaOption'), false);
const canvas = get('mapCanvas');
canvas.clientWidth = 960;
canvas.clientHeight = 650;
canvas.getBoundingClientRect = () => ({left: 0, top: 0});
vm.runInContext("state.mode = 'vertical-x'; updateControls(); render(); state.mode = '3d'; updateControls(); render()", context);
const preliminaryCollected = vm.runInContext('PRELIMINARY_COLLECTED', context);
const collectEndpoint = vm.runInContext('COLLECT_ENDPOINT', context);
const expeditionEndpoint = vm.runInContext('EXPEDITION_ENDPOINT', context);
const recognitionEndpoint = vm.runInContext('RECOGNITION_ENDPOINT', context);
const expeditionCollected = vm.runInContext('EXPEDITION_COLLECTED', context);
const manualData = vm.runInContext('MANUAL_OBSERVATION_DATA', context);
if (!observations) assert.ok(Object.values(manualData.tables).every(rows=>rows.length===0));
if (!expeditionCollected) assert.equal(get('startRecognition').disabled, true);

assert.equal(location.hash, '#truth');
assert.equal(get('truthPanel').classList.contains('hidden'), false);
assert.equal(get('mineralsPanel').classList.contains('hidden'), true);
get('tab-truth').fire('keydown', {key: 'End'});
assert.equal(location.hash, '#minerals');
assert.equal(get('tab-minerals').attributes['aria-selected'], 'true');
assert.equal(get('truthPanel').classList.contains('hidden'), true);
assert.equal(get('mineralsPanel').classList.contains('hidden'), false);
get('tab-preliminary').click();
assert.equal(location.hash, '#preliminary');
assert.equal(get('preliminaryPanel').classList.contains('hidden'), false);
assert.equal(get('expeditionPanel').classList.contains('hidden'), true);
assert.equal(get('preliminaryEmpty').classList.contains('hidden'), preliminaryCollected);
assert.match(html, /<div class="empty-card-actions">\s*<button id="collectPreliminary"[^>]*>[\s\S]*?<\/button>\s*<button id="openManualPreliminary"[^>]*>[\s\S]*?<\/button>\s*<\/div>/);
assert.match(html, /\.empty-card-actions\s*\{[^}]*display:\s*grid;[^}]*gap:\s*12px;/);
assert.match(html, /\.empty-card-actions button\s*\{[^}]*width:\s*100%;[^}]*white-space:\s*normal;/);
assert.equal(get('preliminaryContent').classList.contains('hidden'), !preliminaryCollected);
if (!preliminaryCollected) {
  assert.equal(get('preliminarySections').children.length, 0);
  assert.equal(get('preliminaryTableBody').innerHTML, '');
  assert.equal(get('geophysicalMap').innerHTML, '');
  assert.equal(get('terrainSurveyMap').innerHTML, '');
  assert.equal(get('outcropMap').innerHTML, '');
}
const surveySettings = preliminaryPlan?.methods ?? observations?.plan?.methods ?? {};
const geophysicalTables = ['magnetic_observations', 'gamma_observations'];
const hasMethod = key => Boolean(preliminaryPlan ? surveySettings[key] :
  geophysicalTables.includes(key) ? surveySettings.geophysical_survey?.enabled && observations.table_fields[key] :
  surveySettings[key]?.enabled);
const hasSurvey = [...geophysicalTables, 'terrain_survey', 'outcrops'].some(hasMethod);
assert.equal(get('collectPreliminary').classList.contains('hidden'), !hasSurvey && !observations && !collectEndpoint);
if (collectEndpoint) {
  assert.equal(observations, null);
  assert.equal(vm.runInContext('RECOGNITION_DATA', context), null);
  assert.ok(Object.values(surveySettings).every(method=>!method.points));
  assert.ok(expeditionEndpoint);
  assert.equal(expeditionCollected, false);
  assert.equal(get('startExpedition').disabled, true);
  if (process.argv.includes('--manual')) {
    get('openManualPreliminary').click();
    assert.equal(get('preliminaryContent').classList.contains('hidden'), false);
    assert.equal(get('preliminaryCount').textContent, '0 записей');
    assert.ok(Object.values(manualData.tables).every(rows=>rows.length===0));
    assert.doesNotMatch(get('geophysicalMap').innerHTML, /data-survey-raster/);
    (async () => {
      const row = {campaign_id:manualData.campaign.campaign_id, observation_id:'MANUAL-MAG-01',
        station_id:'MANUAL-STATION-01', x_m:manualData.campaign.width_m/2, y_m:manualData.campaign.height_m/2,
        surface_elevation_m:0, magnetic_anomaly_nt:20, magnetic_sigma_nt:1, position_uncertainty_m:0,
        observation_method:'manual', survey_date:manualData.campaign.date};
      const input = get('preliminaryImportFile');
      input.files=[{name:'magnetic.json',text:async()=>JSON.stringify([row])}];
      await Promise.all(input.fire('change'));
      assert.equal(get('preliminaryImportStatus').dataset.state,'success',get('preliminaryImportStatus').textContent);
      assert.equal(get('startExpedition').disabled, false);
      assert.equal(get('expeditionContent').classList.contains('hidden'), true);
      let requested;
      context.fetch = (url,options) => { requested=[url,options.method,JSON.parse(options.body)]; return Promise.resolve({ok:true}); };
      location.reload=()=>{};
      get('startExpedition').click();
      assert.deepEqual(requested.slice(0,2), [expeditionEndpoint,'POST']);
      assert.deepEqual(requested[2].magnetic_observations,[row]);
      console.log('Manually loaded preliminary data enables expedition without automatic sampling: OK');
    })().catch(error=>{console.error(error);process.exitCode=1;});
  } else {
    let requested;
    context.fetch = (url, options) => {
      requested = [url, options.method];
      return Promise.resolve({ok:true});
    };
    location.reload = () => {};
    get('collectPreliminary').click();
    assert.deepEqual(requested, [collectEndpoint, 'POST']);
    assert.equal(get('collectPreliminary').disabled, true);
    assert.ok(Object.values(manualData.tables).every(rows=>rows.length===0));
  }
  assert.equal(get('expeditionContent').classList.contains('hidden'), true);
  console.log('Pending workspace: no observations before explicit collection: OK');
  if (process.argv.includes('--manual')) return;
  process.exit(0);
}
if (!collectEndpoint && preliminaryCollected && expeditionEndpoint && !expeditionCollected) {
  assert.ok(observations);
  assert.equal(vm.runInContext('RECOGNITION_DATA', context), null);
  assert.equal(observations.summary.hole_count, 0);
  assert.ok(Object.entries(observations.tables).filter(([name])=>!['magnetic_observations','gamma_observations','terrain_observations','outcrop_observations','surface_contacts'].includes(name)).every(([,rows])=>!rows.length));
  get('tab-expedition').click();
  assert.equal(get('expeditionEmpty').classList.contains('hidden'), false);
  assert.equal(get('expeditionContent').classList.contains('hidden'), true);
  assert.equal(get('startExpedition').disabled, false);
  assert.equal(get('recognitionContent').classList.contains('hidden'), true);
  assert.equal(get('mineralsContent').classList.contains('hidden'), true);
  let requested;
  context.fetch = (url, options) => { requested=[url,options.method,JSON.parse(options.body)]; return Promise.resolve({ok:true}); };
  location.reload = () => {};
  get('startExpedition').click();
  assert.deepEqual(requested.slice(0,2), [expeditionEndpoint,'POST']);
  for(const name of Object.keys(requested[2])) assert.equal(JSON.stringify(requested[2][name]), JSON.stringify(observations.tables[name]));
  assert.equal(get('startExpedition').disabled, true);
  console.log('Preliminary-only workspace: expedition starts on its own button: OK');
  process.exit(0);
}
if (expeditionCollected && recognitionEndpoint && !vm.runInContext('RECOGNITION_DATA', context)) {
  get('tab-recognized').click();
  assert.equal(get('recognitionEmpty').classList.contains('hidden'), false);
  assert.equal(get('recognitionContent').classList.contains('hidden'), true);
  assert.equal(get('mineralsContent').classList.contains('hidden'), true);
  assert.equal(get('startRecognition').disabled, false);
  let requested, count = 0;
  context.fetch = (url, options) => { requested=[url,options.method];count++;return Promise.resolve({ok:true}); };
  location.reload = () => {};
  get('startRecognition').click();
  get('startRecognition').click();
  assert.deepEqual(requested,[recognitionEndpoint,'POST']);
  assert.equal(count,1);
  assert.equal(get('startRecognition').disabled,true);
  console.log('Expedition complete: recognition starts only on its own button: OK');
  process.exit(0);
}
if (!preliminaryCollected) {
  if (hasSurvey || observations) get('collectPreliminary').click();
  else if (manualData) get('openManualPreliminary').click();
}
const openedPreliminary=preliminaryCollected||hasSurvey||Boolean(observations||manualData);
assert.equal(get('preliminaryEmpty').classList.contains('hidden'), openedPreliminary);
assert.equal(get('preliminaryContent').classList.contains('hidden'), !openedPreliminary);
get('tab-expedition').click();
assert.equal(get('truthPanel').classList.contains('hidden'), true);
assert.equal(get('mineralsPanel').classList.contains('hidden'), true);
assert.equal(get('preliminaryPanel').classList.contains('hidden'), true);
assert.equal(get('expeditionPanel').classList.contains('hidden'), false);
assert.equal(get('tab-expedition').attributes['aria-selected'], 'true');
assert.equal(nodes.has('expeditionPlan'), false);
assert.equal(nodes.has('expeditionNotes'), false);
for (const prefix of ['preliminary','field']) {
  const choose = get(prefix+'ImportChoose'), file = get(prefix+'ImportFile');
  assert.equal(choose.attributes.type, 'button');
  assert.equal(file.attributes.type, 'file');
  if (observations) {
    let opened = 0;
    file.addEventListener('click', () => opened++);
    choose.click();
    assert.equal(opened, 1, 'Upload button opens file picker');
  }
}

if (!observations) {
  if (hasSurvey) assert.match(get('preliminaryTableBody').innerHTML, /(?:MAG|GAM|TER|OUT)-0001|MET-1/);
  const expectedContacts = process.argv.find(arg=>arg.startsWith('--contacts-expected='));
  if (expectedContacts) {
    const expected = JSON.parse(fs.readFileSync(expectedContacts.slice('--contacts-expected='.length),'utf8'));
    assert.ok(expected.length);
    assert.deepEqual(JSON.parse(JSON.stringify(manualData.tables.surface_contacts)),expected);
  }
  if (preliminaryPlan?.surface_grid) {
    const grid = manualData.surface_grid;
    assert.equal(grid.point_count, grid.columns * grid.rows);
    assert.equal(get('downloadFullSurfaceGrid').classList.contains('hidden'), false);
    for (const channel of Object.values(grid.channels)) assert.equal(Buffer.from(channel.values,'base64').length, 4*grid.point_count);
  }
  assert.equal(get('expeditionEmpty').classList.contains('hidden'), false);
  assert.equal(get('expeditionContent').classList.contains('hidden'), true);
  get('tab-recognized').click();
  assert.equal(get('recognizedPanel').classList.contains('hidden'), false);
  console.log('Empty expedition and workspace navigation: OK');
} else {
  assert.match(get('expeditionMetrics').innerHTML, new RegExp(String(observations.summary.hole_count)));
  assert.ok(!get('holeProfile').innerHTML.includes('NaN'));
  assert.match(get('holeProfile').innerHTML, /Вдоль ствола/);
  assert.ok(!get('holeTrajectory').innerHTML.includes('NaN'));
  const collars = observations.tables.borehole_collars;
  assert.equal(get('profileHole').value, collars[0]?.hole_id ?? '');
  for (const hole of collars) assert.ok(get('profileHole').innerHTML.includes(`value="${hole.hole_id}"`));
  const inclined = observations.tables.borehole_collars.find(hole => hole.dip_deg !== -90);
  if (inclined) {
    get('observationHoleFilter').value = inclined.hole_id;
    get('observationHoleFilter').fire('change');
    assert.equal(get('profileHole').value, inclined.hole_id);
    assert.match(get('surveyMap').innerHTML, new RegExp(`data-hole-trajectory="${inclined.hole_id}"`));
    assert.match(get('holeTrajectory').innerHTML, new RegExp(`data-borehole-path="${inclined.hole_id}"`));
    assert.match(get('holeProfileCaption').textContent, /угол.*азимут/);
    const depth = inclined.total_depth_m * Math.sin(-inclined.dip_deg * Math.PI / 180);
    assert.ok(get('holeTrajectoryCaption').textContent.includes(depth.toLocaleString('ru-RU', {maximumFractionDigits: 8})));
  }
  const lastHole = observations.tables.borehole_collars.at(-1).hole_id;
  get('profileHole').value = lastHole;
  get('profileHole').fire('change');
  assert.equal(get('observationHoleFilter').value, lastHole);
  assert.match(get('holeTrajectory').innerHTML, new RegExp(`data-borehole-path="${lastHole}"`));
  assert.ok(get('surveyMap').innerHTML.includes(`aria-pressed="true" data-hole="${lastHole}"`));
  assert.equal(get('observationCount').textContent, '1 записей');
  const drillingTargets = observations.drilling_targets || {};
  const placementKey = get('surveyPlacementKey');
  assert.equal(placementKey.classList.contains('hidden'), observations.plan.layout !== 'hybrid');
  const lastTarget = drillingTargets[lastHole];
  if (lastTarget) {
    const methodLabel = {magnetic: 'Магнитная аномалия', gamma: 'Повышенный гамма-фон', soil: 'Почвенная аномалия'}[lastTarget.method];
    assert.equal(get('holeProfileTitle').textContent, `${lastHole} · ${methodLabel} · ${lastTarget.observation_id}`);
    assert.ok(placementKey.innerHTML.includes(methodLabel));
    assert.ok(get('surveyMap').innerHTML.includes(lastTarget.observation_id));
  } else {
    assert.equal(get('holeProfileTitle').textContent, lastHole);
  }
  const gammaRows = (observations.tables.downhole_gamma || []).filter(row => row.hole_id === lastHole);
  assert.equal(get('gammaProfilePanel').classList.contains('hidden'), !gammaRows.length);
  if (gammaRows.length) {
    assert.ok(get('gammaProfile').innerHTML.includes(gammaRows[0].measurement_id));
    assert.ok(!get('gammaProfile').innerHTML.includes('NaN'));
    const gammaTab = get('observationTabs').children.find(button => button.textContent === 'Гамма-каротаж');
    gammaTab.click();
    assert.match(get('observationTableHead').innerHTML, /gamma_count_rate_cps/);
    assert.equal(get('observationCount').textContent, `${gammaRows.length.toLocaleString('ru-RU')} записей`);
  }
  const magneticRows = (observations.tables.downhole_magnetic || []).filter(row => row.hole_id === lastHole);
  assert.equal(get('magneticProfilePanel').classList.contains('hidden'), !magneticRows.length);
  if (magneticRows.length) {
    assert.ok(get('magneticProfile').innerHTML.includes(magneticRows[0].measurement_id));
    assert.ok(!get('magneticProfile').innerHTML.includes('NaN'));
    const magneticTab = get('observationTabs').children.find(button => button.textContent === 'Магнитный каротаж');
    magneticTab.click();
    assert.match(get('observationTableHead').innerHTML, /magnetic_susceptibility_si/);
    assert.equal(get('observationCount').textContent, `${magneticRows.length.toLocaleString('ru-RU')} записей`);
  }
  clickMapPoint('surveyMap', 'hole', collars[0].hole_id);
  assert.equal(get('profileHole').value, collars[0].hole_id);
  assert.equal(get('observationHoleFilter').value, collars[0].hole_id);
  assert.match(get('holeTrajectory').innerHTML, new RegExp(`data-borehole-path="${collars[0].hole_id}"`));
  const firstGamma = (observations.tables.downhole_gamma || []).find(row => row.hole_id === collars[0].hole_id);
  if (firstGamma) assert.ok(get('gammaProfile').innerHTML.includes(firstGamma.measurement_id));
  const firstMagnetic = (observations.tables.downhole_magnetic || []).find(row => row.hole_id === collars[0].hole_id);
  if (firstMagnetic) assert.ok(get('magneticProfile').innerHTML.includes(firstMagnetic.measurement_id));
  get('observationTabs').children[2].click();
  assert.match(get('observationTableHead').innerHTML, /Компонент/);
  assert.equal(get('analyteFilterLabel').classList.contains('hidden'), false);
  get('observationHoleFilter').value = '';
  get('observationHoleFilter').fire('change');
  if (observations.summary.assay_count > 50) {
    get('observationNext').click();
    assert.match(get('observationPageInfo').textContent, /^51/);
    get('observationPrevious').click();
    assert.match(get('observationPageInfo').textContent, /^1[–-]/);
  }
  get('observationAnalyteFilter').value = observations.plan.analytes[0].analyte;
  get('observationAnalyteFilter').fire('change');
  const matchingCount = observations.tables.borehole_assays.filter(row => row.analyte === observations.plan.analytes[0].analyte).length;
  assert.equal(get('observationCount').textContent, `${matchingCount.toLocaleString('ru-RU')} записей`);
  get('tab-recognized').click();
  assert.equal(get('recognizedPanel').classList.contains('hidden'), false);
  assert.equal(get('expeditionPanel').classList.contains('hidden'), true);
  get('tab-recognized').fire('keydown', {key: 'ArrowLeft'});
  assert.equal(get('expeditionPanel').classList.contains('hidden'), false);
  get('downloadObservations').click();
  get('downloadObservationCsv').click();
  const hasOutcrops = hasMethod('outcrops');
  const hasTerrainSurvey = hasMethod('terrain_survey');
  const geophysicalMethods = geophysicalTables.filter(hasMethod);
  const fieldMethods = get('expeditionSections').children.map(button => button.dataset.method);
  const surveyButtons = get('preliminarySections').children;
  assert.deepEqual(fieldMethods, ['boreholes', 'surface', 'trenches', 'structures', 'quality']);
  assert.deepEqual(surveyButtons.map(button => button.dataset.method),
    ['magnetic_observations','gamma_observations','terrain_survey','outcrops','surface_contacts'].filter(k=>observations.table_fields[k==='terrain_survey'?'terrain_observations':k==='outcrops'?'outcrop_observations':k]));
  assert.equal(get('preliminaryEmpty').classList.contains('hidden'), surveyButtons.length > 0);
  assert.equal(get('preliminaryContent').classList.contains('hidden'), surveyButtons.length === 0);
  get('expeditionSections').children[1].click();
  assert.equal(get('surfaceOverview').classList.contains('hidden'), false);
  assert.equal(get('boreholeOverview').classList.contains('hidden'), true);
  assert.ok(!get('surfaceMap').innerHTML.includes('NaN'));
  const surfaceSample = observations.tables.surface_geochemistry?.[0]?.sample_id;
  if (surfaceSample) {
    get('observationSampleFilter').value = surfaceSample;
    get('observationSampleFilter').fire('input');
    const count = observations.tables.surface_geochemistry.filter(row => row.sample_id === surfaceSample).length;
    assert.equal(get('observationCount').textContent, `${count} записей`);
    assert.equal(get('surfaceSampleSelect').value, surfaceSample);
    const lastSample = observations.tables.surface_geochemistry.at(-1).sample_id;
    get('surfaceSampleSelect').value = lastSample;
    get('surfaceSampleSelect').fire('change');
    assert.equal(get('observationSampleFilter').value, lastSample);
    assert.ok(get('surfaceSampleDetail').textContent.includes(lastSample));
    assert.ok(get('surfaceMap').innerHTML.includes(`aria-pressed="true" data-sample="${lastSample}"`));
    clickMapPoint('surfaceMap', 'sample', surfaceSample);
    assert.equal(get('surfaceSampleSelect').value, surfaceSample);
    get('surfaceSampleSelect').value = '';
    get('surfaceSampleSelect').fire('change');
    assert.equal(get('observationCount').textContent, `${observations.tables.surface_geochemistry.length.toLocaleString('ru-RU')} записей`);
  }
  get('downloadMethodGeoJson').click();
  get('expeditionSections').children[2].click();
  assert.equal(get('trenchOverview').classList.contains('hidden'), false);
  assert.equal(get('observationSampleFilter').value, '');
  assert.ok(!get('trenchProfile').innerHTML.includes('NaN'));
  if (observations.tables.trenches?.length) {
    const identifier = observations.tables.trenches.at(-1).trench_id;
    get('trenchSelect').value = identifier;
    get('trenchSelect').fire('change');
    assert.match(get('trenchCaption').textContent, new RegExp(identifier));
    if (observations.plan.methods?.trenches?.placements?.[identifier] === 'background') {
      assert.match(get('trenchCaption').textContent, /фоновый участок/);
    }
    assert.equal(get('observationTrenchFilter').value, identifier);
    const firstTrench = observations.tables.trenches[0].trench_id;
    get('observationTrenchFilter').value = firstTrench;
    get('observationTrenchFilter').fire('change');
    assert.equal(get('trenchSelect').value, firstTrench);
    clickMapPoint('trenchMap', 'trench', identifier);
    assert.equal(get('trenchSelect').value, identifier);
    get('observationTabs').children[2].click();
    assert.equal(get('analyteFilterLabel').classList.contains('hidden'), false);
  }
  get('downloadMethodGeoJson').click();
  get('expeditionSections').children[3].click();
  assert.equal(get('structureOverview').classList.contains('hidden'), false);
  assert.equal(get('observationTabs').children.length, 2);
  get('expeditionSections').children[4].click();
  assert.equal(get('qualityOverview').classList.contains('hidden'), false);
  get('observationQcFilter').value = 'fail';
  get('observationQcFilter').fire('change');
  const failCount = (observations.tables.quality_control || []).filter(row => row.qc_flag === 'fail').length;
  assert.equal(get('observationCount').textContent, `${failCount.toLocaleString('ru-RU')} записей`);
  const sourceDownloads = [];
  for (const source of observations.borehole_sources || []) {
    get('expeditionSections').children[0].click();
    get('observationSourceFilter').value = source.kind;
    get('observationSourceFilter').fire('change');
    assert.equal(get('profileSource').value, source.kind);
    assert.equal(get('observationCount').textContent, `${source.summary.hole_count.toLocaleString('ru-RU')} записей`);
    assert.equal(get('downloadDrillingSource').classList.contains('hidden'), false);
    assert.equal(get('downloadObservationCsv').textContent, 'CSV источника');
    const ids = new Set(source.hole_ids);
    for (const hole of observations.tables.borehole_collars) {
      if (!ids.has(hole.hole_id)) {
        assert.ok(!get('profileHole').innerHTML.includes(`value="${hole.hole_id}"`));
        assert.ok(!get('observationHoleFilter').innerHTML.includes(`value="${hole.hole_id}"`));
        assert.ok(!get('surveyMap').innerHTML.includes(`data-hole="${hole.hole_id}"`));
      }
    }
    assert.equal(get('profileHole').disabled, !source.hole_ids.length);
    if (!source.hole_ids.length) assert.equal(get('holeProfileTitle').textContent, 'В этом источнике нет скважин');
    const index = blobs.length;
    get('downloadDrillingSource').click();
    get('downloadObservationCsv').click();
    sourceDownloads.push({source, index});
    get('observationTabs').children[2].click();
    assert.equal(get('observationCount').textContent, `${source.summary.assay_count.toLocaleString('ru-RU')} записей`);
  }
  if (observations.borehole_sources?.length) {
    get('profileSource').value = '';
    get('profileSource').fire('change');
    assert.equal(get('observationSourceFilter').value, '');
    for (const hole of collars) assert.ok(get('profileHole').innerHTML.includes(`value="${hole.hole_id}"`));
  }
  get('expeditionSections').children[1].click();
  assert.equal(get('observationSourceFilter').value, '');
  assert.equal(get('sourceFilterLabel').classList.contains('hidden'), true);
  assert.equal(get('downloadDrillingSource').classList.contains('hidden'), true);
  assert.equal(get('downloadObservationCsv').textContent, 'CSV всей таблицы');
  const recognition = vm.runInContext('RECOGNITION_DATA', context);
  const recognitionDownload = blobs.length;
  let reconstructedDownload = null;
  get('tab-recognized').click();
  assert.equal(get('recognitionEmpty').classList.contains('hidden'), Boolean(recognition));
  if (recognition) {
    assert.equal(get('recognitionContent').classList.contains('hidden'), false);
    for (const id of ['recognitionMap', 'recognitionTargets', 'recognitionAnalyte',
      'reconstructionMode', 'reconstructionSlice', 'reconstructionLayer', 'backToReconstruction',
      'reconstructionCellInfo', 'reconstructionExtent', 'openMineralResults', 'recognitionSummary']) {
      assert.equal(nodes.has(id), false, `Removed control #${id}`);
    }
    get('downloadRecognition').click();
    const model = recognition.reconstructed_map;
    if (model) {
      assert.equal(get('reconstructedModel').classList.contains('hidden'), false);
      assert.ok(nodes.has('currentQualityReport'));
      assert.equal(nodes.has('seriesQualityReport'), false);
      assert.doesNotMatch(html, /<summary>Оценка (?:объёма и массы по ископаемым|перспективных участков)<\/summary>/);
      assert.doesNotMatch(html, /<h2>Серия экспериментов<\/h2>/);
      assert.equal((html.match(/data-quality-metric=/g)||[]).length,4);
      assert.equal((html.match(/download="quality_report_current.md"/g)||[]).length,1);
      assert.doesNotMatch(html, /download="quality_report_series.md"/);
      assert.ok(html.indexOf('id="reconstructionSvg"') < html.indexOf('id="recognitionQualityReports"'));
      assert.ok(html.indexOf('id="recognitionQualityReports"') < html.indexOf('id="mineralsPanel"'));
      const svg = get('reconstructionSvg');
      const volume = svg.innerHTML;
      assert.ok(!volume.includes('NaN'));
      assert.match(volume, /<g data-model-outline="true" fill="none"/);
      const oreVoxels = new Set(model.mineral_zones.flatMap(zone => zone.cells.map(cell => cell[0])));
      const polygons = [...volume.matchAll(/<polygon\b[^>]*>/g)].map(match => match[0]);
      // At the default angle only outward-facing, non-internal faces are drawn.
      function expectedSurface(allowed) {
        const {width_cells:nx,height_cells:ny,depth_cells:nz}=model.dimensions;
        const visible=new Map();
        const priority={2:0,1:1,3:2};
        for(const zone of model.mineral_zones)for(const [i,status] of zone.cells){
          if(allowed.includes(status)&&(!visible.has(i)||priority[status]<priority[visible.get(i).status]))visible.set(i,{zone,status});
        }
        let count=0;const voxels=new Set();
        for(const [i,{zone}] of visible){
          const x=i%nx,y=Math.floor(i/nx)%ny,z=Math.floor(i/(nx*ny));
          for(const [a,b,c] of [[x,y,z-1],[x,y+1,z],[x-1,y,z]]){
            if(a<0||a>=nx||b<0||b>=ny||c<0||c>=nz||visible.get((c*ny+b)*nx+a)?.zone.zone_id!==zone.zone_id){count++;voxels.add(i);}
          }
        }
        return {count,voxels};
      }
      const expected=expectedSurface([1,2,3]);
      assert.equal(polygons.length, expected.count);
      assert.ok(polygons.length<=oreVoxels.size*3);
      const drawnVoxels = new Set(polygons.map(p => Number(p.match(/data-voxel="(\d+)"/)[1])));
      assert.deepEqual([...drawnVoxels].sort((a,b)=>a-b), [...expected.voxels].sort((a,b)=>a-b));
      assert.doesNotMatch(get('reconstructionLegend').innerHTML, /Полупрозрачные породы/);
      assert.match(get('reconstructionLegend').innerHTML, /Гипотеза формы/);
      const proofFilter = get('reconstructionEvidence');
      proofFilter.value = 'observed'; proofFilter.fire('change');
      assert.doesNotMatch(svg.innerHTML, /data-support="[13]"/);
      assert.doesNotMatch(svg.innerHTML, /data-prospect=/);
      assert.equal((svg.innerHTML.match(/<polygon\b/g)||[]).length, expectedSurface([2]).count);
      proofFilter.value = 'interpolated'; proofFilter.fire('change');
      assert.doesNotMatch(svg.innerHTML, /data-support="3"/);
      assert.doesNotMatch(svg.innerHTML, /data-prospect=/);
      const prospects=model.prospective_areas??[];
      proofFilter.value='prospective';proofFilter.fire('change');
      assert.doesNotMatch(svg.innerHTML, /data-voxel=/);
      assert.equal((svg.innerHTML.match(/data-prospect=/g)||[]).length,prospects.reduce((sum,a)=>sum+a.surface_cells.length,0));
      if (model.prospect_fusion?.surface_fields?.length) {
        proofFilter.value = 'surface_index'; proofFilter.fire('change');
        assert.doesNotMatch(svg.innerHTML, /data-voxel=/);
        assert.doesNotMatch(svg.innerHTML, /data-prospect=/);
        assert.equal((svg.innerHTML.match(/data-surface-score=/g)||[]).length, model.dimensions.width_cells*model.dimensions.height_cells);
        assert.match(get('reconstructionLegend').innerHTML, /Нет данных/);
        assert.match(get('reconstructionLegend').innerHTML, /не вероятность/);
      }
      proofFilter.value = 'all'; proofFilter.fire('change');
      assert.equal(svg.innerHTML, volume);
      if(model.summary.forecast_mineral_cells>0) assert.match(svg.innerHTML, /data-support="3"/);
      get('reconstructionRotateRight').click();
      assert.notEqual(svg.innerHTML, volume, 'Rotation must change projected geometry');
      get('reconstructionRotateLeft').click();
      get('reconstructionResetView').click();
      assert.equal(svg.innerHTML, volume);
      svg.fire('pointerdown', {button:0, pointerId:1, clientX:200});
      svg.fire('pointermove', {pointerId:1, clientX:260});
      svg.fire('pointerup', {pointerId:1});
      const rotated = svg.innerHTML;
      assert.notEqual(rotated, volume, 'Dragging must rotate the model');
      svg.fire('click', {target:{closest:()=>null}});
      svg.fire('wheel', {deltaY:-120});
      assert.notEqual(svg.innerHTML, rotated, 'Wheel must scale the model');
      get('reconstructionResetView').click();
      assert.equal(svg.innerHTML, volume);
      if (model.mineral_zones.length) {
        const zone = model.mineral_zones[0];
        get('reconstructionMineral').value = zone.mineral_id;
        get('reconstructionMineral').fire('change');
        assert.ok(get('reconstructionSvg').innerHTML.includes(`fill="${zone.color}"`));
        assert.ok(!get('reconstructionSvg').innerHTML.includes('NaN'));
        const voxel = Number([...get('reconstructionSvg').innerHTML.matchAll(/data-voxel="(\d+)"/g)].map(m=>m[1]).find(i=>zone.cells.some(c=>c[0]===Number(i))));
        assert.ok(Number.isFinite(voxel));
        clickMapPoint('reconstructionSvg','voxel',voxel);
        assert.ok(get('reconstructionSvg').innerHTML.includes(`data-voxel="${voxel}" data-selected="true"`));
        assert.ok(get('reconstructionSvg').innerHTML.includes(zone.zone_id));
        get('reconstructionMineral').value = '';
        get('reconstructionMineral').fire('change');
      } else {
        if(prospects.length)assert.match(volume,/data-prospect=/);else assert.match(volume, /Нет рудных зон/);
      }
      get('tab-minerals').click();
      assert.equal(location.hash, '#minerals');
      assert.equal(get('mineralsContent').classList.contains('hidden'), false);
      const mineralMetrics = [...get('mineralResultsMetrics').innerHTML.matchAll(/<div class="metric-card"><strong>(.*?)<\/strong><span>(.*?)<\/span><\/div>/g)].map(match => match.slice(1));
      assert.deepEqual(mineralMetrics, [
        [String(model.summary.mineral_types), 'видов ископаемых'],
        [String(model.summary.estimated_deposit_count ?? model.summary.mineral_zone_count), 'предполагаемых залежей'],
        [String(prospects.length), 'перспективных участков'],
      ]);
      assert.equal((get('prospectiveAreaList').innerHTML.match(/data-prospect-row=/g)||[]).length,prospects.length);
      const prospectHeader = html.match(/<thead><tr>((?:(?!<\/thead>)[\s\S])*?)<\/tr><\/thead><tbody id="prospectiveAreaList">/)[1];
      assert.deepEqual([...prospectHeader.matchAll(/<th>(.*?)<\/th>/g)].map(match=>match[1]), ['Участок','X / Y, м','Поддержка / индекс','Площадь проекции, м²','Наблюдения']);
      for(const row of get('prospectiveAreaList').innerHTML.matchAll(/<tr data-prospect-row="[^"]+">([\s\S]*?)<\/tr>/g)){
        assert.equal((row[1].match(/<td>/g)||[]).length,5);
      }
      if(!prospects.length) assert.match(get('prospectiveAreaList').innerHTML, /colspan="5"/);
      if(prospects.length){
        const area=prospects[0];
        get('prospectiveAreaList').fire('click',{target:{closest:selector=>selector==='[data-show-prospect]'?{dataset:{showProspect:area.prospect_id}}:null}});
        assert.equal(location.hash,'#recognized');
        assert.equal(proofFilter.value,'prospective');
        assert.match(svg.innerHTML,new RegExp('data-prospect="'+area.prospect_id+'" data-active="true"'));
        assert.equal(get('reconstructionProspectDetail').classList.contains('hidden'),false);
        assert.match(get('reconstructionProspectDetail').textContent,/глубина и запасы не определены/);
        if(area.assessment){assert.match(get('prospectiveAreaList').innerHTML,/Вклад признаков/);assert.match(get('prospectiveAreaList').innerHTML,/data-assessment-index=/);assert.match(get('reconstructionProspectDetail').textContent,/индекс/);}
        proofFilter.value='all';proofFilter.fire('change');get('tab-minerals').click();
      }
      if (model.mineral_zones.length) {
        const zone = model.mineral_zones[0];
        assert.ok(get('mineralZoneList').innerHTML.includes(zone.zone_id));
        const zoneCards = [...get('mineralZoneList').innerHTML.matchAll(/<article class="zone-card"[^>]*>([\s\S]*?)<\/article>/g)].map(match=>match[1]);
        assert.equal(zoneCards.length, model.mineral_zones.length);
        for (const card of zoneCards) {
          const detailStart = card.indexOf('<details class="zone-details"><summary>Подробности расчёта и наблюдений</summary>');
          assert.ok(detailStart > 0, 'Technical details must be collapsed by default');
          const overview = card.slice(0,detailStart);
          const details = card.slice(detailStart);
          assert.match(overview, /data-zone="[^"]+">Показать на карте/);
          assert.doesNotMatch(overview, /Ячейки:|Пиковое измеренное содержание:|Оценённые границы зоны:|Измеренные интервалы:|data-resource-scenario=|Вклад наблюдений в оценку/);
          assert.match(details, /Оценённые границы зоны:/);
          assert.match(details, /Измеренные интервалы:/);
          if(overview.includes('class="zone-summary"')){
            assert.deepEqual([...overview.matchAll(/<dt>(.*?)<\/dt>/g)].map(match=>match[1]), ['Оценочный объём','Масса минерализованной породы','Масса компонента']);
          }
        }
        if(zone.assessment){assert.match(get('mineralZoneList').innerHTML,/Индекс обоснованности/);assert.match(get('mineralZoneList').innerHTML,/Поддержка границ/);assert.match(get('mineralZoneList').innerHTML,/Вклад наблюдений в оценку/);assert.match(get('mineralZoneList').innerHTML,/data-assessment-index=/);}
        if (zone.resources) {
          assert.match(get('mineralZoneList').innerHTML, /Оценочный объём/);
          assert.match(get('mineralZoneList').innerHTML, /Масса минерализованной породы/);
          assert.match(get('mineralZoneList').innerHTML, /Масса компонента/);
        }
        if((model.mineral_deposit_estimates||[]).some(e=>e.resources?.scenarios)){
          assert.equal(nodes.has('resourceScenarioPanel'),false);
          assert.equal(nodes.has('mineralResourceScenarios'),false);
          assert.match(get('mineralZoneList').innerHTML,/data-resource-scenario="lower"/);
          assert.match(get('mineralZoneList').innerHTML,/data-resource-scenario="base"/);
          assert.match(get('mineralZoneList').innerHTML,/data-resource-scenario="upper"/);
          assert.match(get('mineralZoneList').innerHTML,/Полный объём блоков/);
          assert.match(get('reconstructionSvg').innerHTML,/заполнение/);
        }
        for (const estimate of model.mineral_deposit_estimates || []) {
          const expectedCount = model.mineral_zones.filter(z => z.mineral_id === estimate.mineral_id).length;
          assert.equal(estimate.estimated_deposit_count, expectedCount);
          assert.ok(get('mineralResultsFilter').innerHTML.includes('value="'+estimate.mineral_id+'"'));
        }
        get('mineralResultsFilter').value = zone.mineral_id;
        get('mineralResultsFilter').fire('change');
        assert.equal(get('mineralResultsFilter').value, zone.mineral_id);
        assert.equal((get('mineralZoneList').innerHTML.match(/class="zone-card"/g) || []).length, model.mineral_zones.filter(z => z.mineral_id === zone.mineral_id).length);
        clickMapPoint('mineralZoneList', 'zone', zone.zone_id);
        assert.equal(location.hash, '#recognized');
        assert.equal(get('reconstructionMineral').value, zone.mineral_id);
        const selectedVoxel = Number(get('reconstructionSvg').innerHTML.match(/data-voxel="(\d+)" data-selected="true"/)?.[1]);
        assert.ok(zone.cells.some(c=>c[0]===selectedVoxel), 'The selected zone must highlight a visible boundary cell');
        assert.ok(get('reconstructionSvg').innerHTML.includes(zone.zone_id));
      } else {
        assert.match(get('mineralZoneList').innerHTML, /Нет выделенных зон/);
        get('tab-recognized').click();
      }
      assert.equal(location.hash, '#recognized');
      reconstructedDownload = blobs.length;
      get('downloadReconstructedMap').click();
    }
  }
  const fieldTable = get('observationTableHead').innerHTML;
  get('tab-preliminary').click();
  const selectSurvey = name => surveyButtons.find(button => button.dataset.method === name).click();
  function checkSurfaceReadings(table) {
    const encoded = vm.runInContext('SURFACE_GRID_READINGS', context)[table];
    if (!encoded) return;
    const total = observations.surface_grid.point_count;
    const number = value => value.toLocaleString('ru-RU', {maximumFractionDigits: 8});
    const body = get('preliminaryTableBody');
    const mode = get('preliminaryTableMode');
    assert.equal(mode.value, 'readings');
    assert.equal(get('preliminaryCount').textContent, `${number(total)} записей`);
    assert.equal((body.innerHTML.match(/<tr>/g) ?? []).length, Math.min(50, total));
    assert.ok(body.innerHTML.includes(`<td>${number(Buffer.from(encoded,'base64').readFloatLE(0))}</td>`));
    if (total > 50) {
      get('preliminaryNext').click();
      assert.match(body.innerHTML, /<td>MET-51<\/td>/);
      const jump = get('preliminaryJump');
      jump.value = String(Math.ceil(total / 50));
      jump.fire('change');
      assert.ok(body.innerHTML.includes(`<td>MET-${total}</td>`));
      assert.ok(get('preliminaryNext').disabled);
    }
    mode.value = 'summary';
    mode.fire('change');
  }
  function checkPreliminarySelection(map, rows) {
    const filter = get('preliminaryPointFilter');
    assert.equal(filter.disabled, !rows.length);
    if (!rows.length) return;
    const last = rows.at(-1).observation_id;
    assert.ok(filter.innerHTML.includes(`value="${last}"`));
    filter.value = last;
    filter.fire('change');
    assert.equal(get('preliminaryCount').textContent, '1 записей');
    assert.ok(get('preliminaryTableBody').innerHTML.includes(last));
    assert.ok(get('preliminaryPointDetail').innerHTML.includes(last));
    assert.ok(get(map).innerHTML.includes(`aria-pressed="true" data-observation="${last}"`));
    const first = rows[0].observation_id;
    clickMapPoint(map, 'observation', first);
    assert.equal(filter.value, first);
    assert.ok(get('preliminaryTableBody').innerHTML.includes(first));
    filter.value = '';
    filter.fire('change');
    assert.equal(get('preliminaryCount').textContent, `${rows.length.toLocaleString('ru-RU')} записей`);
  }
  const outcropDownload = blobs.length;
  if (hasOutcrops) {
    selectSurvey('outcrops');
    assert.equal(get('outcropOverview').classList.contains('hidden'), false);
    const outcrops = observations.tables.outcrop_observations;
    assert.ok(!get('outcropMap').innerHTML.includes('NaN'));
    assert.equal((get('outcropMap').innerHTML.match(/<circle/g) || []).length, outcrops.length);
    checkPreliminarySelection('outcropMap', outcrops);
    get('downloadPreliminaryGeoJson').click();
  }
  if (observations.tables.surface_contacts?.length) {
    selectSurvey('surface_contacts');
    assert.equal(get('surfaceContactOverview').classList.contains('hidden'), false);
    assert.equal((get('surfaceContactMap').innerHTML.match(/<line class="hole-dot"/g) || []).length, observations.tables.surface_contacts.length);
    checkPreliminarySelection('surfaceContactMap', observations.tables.surface_contacts);
  }
  const terrainDownload = blobs.length;
  if (hasTerrainSurvey) {
    selectSurvey('terrain_survey');
    assert.equal(get('terrainSurveyOverview').classList.contains('hidden'), false);
    const terrain = observations.tables.terrain_observations;
    assert.ok(!get('terrainSurveyMap').innerHTML.includes('NaN'));
    assert.equal((get('terrainSurveyMap').innerHTML.match(/<circle/g) || []).length, terrain.length);
    if (terrain.length) assert.match(get('terrainSurveyMap').innerHTML, /data-survey-raster/);
    checkSurfaceReadings('terrain_observations');
    assert.match(get('preliminaryTableHead').innerHTML, /Тип рельефа/);
    checkPreliminarySelection('terrainSurveyMap', terrain);
    get('downloadPreliminaryGeoJson').click();
  }
  const geophysicalDownloads = [];
  for (const table of geophysicalMethods) {
    selectSurvey(table);
    assert.equal(get('geophysicalOverview').classList.contains('hidden'), false);
    const field = observations.tables[table];
    assert.equal((get('geophysicalMap').innerHTML.match(/<circle/g) || []).length, field.length);
    assert.ok(!get('geophysicalMap').innerHTML.includes('NaN'));
    const magnetic = table === 'magnetic_observations';
    if (field.length) {
      assert.match(get('geophysicalMap').innerHTML, magnetic ? /нТл/ : /имп\/с/);
      assert.match(get('geophysicalMap').innerHTML, /data-survey-raster/);
    }
    checkSurfaceReadings(table);
    assert.match(get('preliminaryTableHead').innerHTML, magnetic ? /magnetic_anomaly_nt/ : /gamma_count_rate_cps/);
    assert.doesNotMatch(get('preliminaryTableHead').innerHTML, magnetic ? /gamma_count_rate_cps/ : /magnetic_anomaly_nt/);
    checkPreliminarySelection('geophysicalMap', field);
    if (field.length > 50) {
      get('preliminaryNext').click();
      assert.match(get('preliminaryPageInfo').textContent, /^51/);
    }
    geophysicalDownloads.push({table, index: blobs.length, magnetic});
    get('downloadPreliminaryGeoJson').click();
    get('downloadPreliminaryCsv').click();
  }
  const preliminaryTable = get('preliminaryTableHead').innerHTML;
  get('tab-preliminary').fire('keydown', {key: 'ArrowRight'});
  assert.equal(location.hash, '#expedition');
  assert.equal(get('observationTableHead').innerHTML, fieldTable);
  get('tab-expedition').fire('keydown', {key: 'ArrowLeft'});
  assert.equal(location.hash, '#preliminary');
  assert.equal(get('preliminaryTableHead').innerHTML, preliminaryTable);
  Promise.all(blobs.map(blob => blob.text())).then(async values => {
    const [json, csv, surfaceJson, trenchJson] = values;
    assert.equal(json, JSON.stringify(observations, null, 2));
    assert.equal(csv.split('\r\n').length, observations.tables.borehole_assays.length + 2);
    assert.match(csv, /^"campaign_id","sample_id","hole_id"/);
    assert.equal(JSON.parse(surfaceJson).features.length, observations.tables.surface_geochemistry.length);
    assert.equal(JSON.parse(trenchJson).features.length, observations.tables.trenches.length);
    if (recognition) assert.equal(values[recognitionDownload], JSON.stringify(recognition, null, 2));
    if (reconstructedDownload !== null) assert.equal(values[reconstructedDownload], JSON.stringify(recognition.reconstructed_map, null, 2));
    for (const [enabled, index, table] of [
      [hasOutcrops, outcropDownload, 'outcrop_observations'],
      [hasTerrainSurvey, terrainDownload, 'terrain_observations'],
    ]) {
      if (enabled) assert.deepEqual(JSON.parse(values[index]), JSON.parse(JSON.stringify(observations.geojson[table])));
    }
    for (const {table, index, magnetic} of geophysicalDownloads) {
      assert.deepEqual(JSON.parse(values[index]), JSON.parse(JSON.stringify(observations.geojson[table])));
      const surveyCsv = values[index + 1];
      const header = surveyCsv.split('\r\n')[0];
      assert.match(header, magnetic ? /"magnetic_anomaly_nt"/ : /"gamma_count_rate_cps"/);
      assert.doesNotMatch(header, magnetic ? /"gamma_count_rate_cps"/ : /"magnetic_anomaly_nt"/);
      assert.equal(surveyCsv.split('\r\n').length, observations.tables[table].length + 2);
    }
    for (const {source, index} of sourceDownloads) {
      const pack = JSON.parse(values[index]);
      assert.equal(pack.source.kind, source.kind);
      assert.equal(pack.data_kind, 'borehole_observation_source');
      for (const name of source.table_names) {
        const ids = new Set(source.hole_ids);
        const expected = observations.tables[name].filter(row => ids.has(row.hole_id));
        assert.equal(JSON.stringify(pack.tables[name]), JSON.stringify(expected));
      }
      const refined = pack.plan.core_resampling?.intervals_by_hole ?? {};
      assert.ok(Object.keys(refined).every(id=>source.hole_ids.includes(id)));
      assert.equal(values[index + 1].split('\r\n').length, source.summary.hole_count + 2);
      const path = require('node:path');
      const folder = path.dirname(process.argv[2] || 'output/map/map_view.html');
      const savedSource = path.join(folder, 'observations', source.directory, 'observations.json');
      if (fs.existsSync(savedSource)) {
        // JSON.stringify normalizes negative zero in the browser download.
        const saved = JSON.parse(fs.readFileSync(savedSource, 'utf8'),
          (_key, value) => Object.is(value, -0) ? 0 : value);
        // The viewer upgrades legacy combined survey bundles to 1.7, but
        // leaves the archived source files and their original schema untouched.
        if (saved.schema_version === '1.6' && pack.schema_version === '1.7') {
          const archive = JSON.parse(fs.readFileSync(path.join(folder, 'observations', 'observations.json'), 'utf8'));
          assert.ok(archive.tables.geophysical_observations);
          saved.schema_version = '1.7';
        }
        assert.deepEqual(pack, saved);
      }
    }
    // Exercise both upload controls, including rejection without mutation.
    async function upload(id, name, payload) {
      const input=get(id);
      input.files=[{name,text:async()=>typeof payload==='string'?payload:JSON.stringify(payload)}];
      await Promise.all(input.fire('change'));
    }
    const table=observations.tables.magnetic_observations?.length?'magnetic_observations':'terrain_observations';
    const method=table==='terrain_observations'?'terrain_survey':table;
    if(observations.tables[table]?.length){
      get('tab-preliminary').click();selectSurvey(method);
      get('preliminaryTableMode').value = 'summary';
      get('preliminaryTableMode').fire('change');
      const original=observations.tables[table].length;
      const manual={...observations.tables[table][0],observation_id:'MANUAL-UI-SURVEY-TEST',x_m:observations.campaign.width_m/2,y_m:observations.campaign.height_m/2};
      if(manual.station_id)manual.station_id='MANUAL-STATION-TEST';
      await upload('preliminaryImportFile','manual.json',[manual]);
      assert.equal(get('preliminaryImportStatus').dataset.state,'success',get('preliminaryImportStatus').textContent);
      assert.doesNotMatch(get('preliminaryImportStatus').textContent,/не удалось обновить отображение/);
      assert.equal(observations.tables[table].length,original+1);
      assert.ok(get('preliminaryPointFilter').innerHTML.includes(manual.observation_id));
      assert.ok(get(table==='terrain_observations'?'terrainSurveyMap':'geophysicalMap').innerHTML.includes(manual.observation_id));
      assert.equal(get('recognitionContent').classList.contains('hidden'),true);
      assert.equal(get('mineralsContent').classList.contains('hidden'),true);
      await upload('preliminaryImportFile','renamed.json',[manual]);
      assert.equal(get('preliminaryImportStatus').dataset.state,'duplicate');
      assert.equal(observations.tables[table].length,original+1);
      await upload('preliminaryImportFile','conflict.json',[{...manual,surface_elevation_m:manual.surface_elevation_m+1}]);
      assert.equal(get('preliminaryImportStatus').dataset.state,'error');
      assert.equal(observations.tables[table].length,original+1);
      assert.match(get('preliminaryImportStatus').textContent,/Конфликт дубликата/);
      get('preliminaryImportTemplate').click();
      assert.equal((await blobs.at(-1).text()).trim(),observations.table_fields[table].map(f=>'"'+f+'"').join(','));
    }
    get('tab-expedition').click();
    get('expeditionSections').children.find(button=>button.dataset.method==='boreholes').click();
    const count=observations.tables.borehole_collars.length;
    const newHole={...observations.tables.borehole_collars[0],hole_id:'MANUAL-BH-UI-TEST',dip_deg:-90,azimuth_deg:0,total_depth_m:20,x_m:observations.campaign.width_m/2,y_m:observations.campaign.height_m/2};
    await upload('fieldImportFile','new_hole.json',[newHole]);
    assert.equal(get('fieldImportStatus').dataset.state,'success',get('fieldImportStatus').textContent);
    assert.doesNotMatch(get('fieldImportStatus').textContent,/не удалось обновить отображение/);
    assert.equal(observations.tables.borehole_collars.length,count+1);
    assert.equal(observations.summary.hole_count,count+1);
    assert.ok(get('profileHole').innerHTML.includes(newHole.hole_id));
    if (observations.table_fields.downhole_magnetic) {
      const magneticTab=get('observationTabs').children.find(button=>button.textContent==='Магнитный каротаж');
      magneticTab.click();
      const row={campaign_id:observations.campaign.campaign_id,hole_id:newHole.hole_id,measurement_id:'MANUAL-MAG-UI-TEST',from_m:0,to_m:1,depth_m:.5,magnetic_susceptibility_si:.002,magnetic_sigma_si:.00005,measurement_method:'logger',logged_date:observations.campaign.date};
      const initial=observations.tables.downhole_magnetic.length;
      await upload('fieldImportFile','magnetic_log.json',[row]);
      assert.equal(get('fieldImportStatus').dataset.state,'success',get('fieldImportStatus').textContent);
      assert.doesNotMatch(get('fieldImportStatus').textContent,/не удалось обновить отображение/);
      assert.equal(observations.tables.downhole_magnetic.length,initial+1);
      get('profileHole').value=newHole.hole_id;get('profileHole').fire('change');
      assert.equal(get('magneticProfilePanel').classList.contains('hidden'),false);
      assert.ok(get('magneticProfile').innerHTML.includes(row.measurement_id));
      await upload('fieldImportFile','magnetic_again.json',[row]);
      assert.equal(get('fieldImportStatus').dataset.state,'duplicate');
      get('fieldImportTemplate').click();
      assert.equal((await blobs.at(-1).text()).trim(),observations.table_fields.downhole_magnetic.map(f=>'"'+f+'"').join(','));
    }
    get('fieldImportExport').click();
    const merged=JSON.parse(await blobs.at(-1).text());
    assert.equal(merged.tables.borehole_collars.at(-1).hole_id,newHole.hole_id);
    assert.ok(merged.import_log.length>=1);
    get('fieldImportWorkbook').click();
    const expectedWorkbook=fs.readFileSync(require('node:path').join(__dirname,'../templates/observations/manual/manual_observations.xlsx'));
    assert.deepEqual(Buffer.from(await blobs.at(-1).arrayBuffer()), expectedWorkbook);
    console.log('Expedition views, recognition map, filters, downloads and manual observation imports: OK');
  }).catch(error => { console.error(error); process.exitCode = 1; });
}
