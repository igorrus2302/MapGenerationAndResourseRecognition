"""Independent visualization of the estimated geological grid and mineral zones."""

RECONSTRUCTION_STYLES = r'''
    .reconstruction-panel { margin-bottom:18px; }
    .evaluation-reports { display:grid; gap:18px; margin-top:18px; }
    .evaluation-panel { min-width:0; }
    .evaluation-heading { display:flex; align-items:flex-start; justify-content:space-between; gap:12px; flex-wrap:wrap; }
    .evaluation-heading h2 { margin:0 0 5px; }
    .evaluation-heading p { margin:0; }
    .evaluation-download { display:inline-block; padding:7px 10px; border:1px solid var(--line); background:var(--surface); color:var(--ink); text-decoration:none; font-size:12px; }
    .evaluation-download:hover { border-color:var(--highlight); }
    .evaluation-metrics { margin:14px 0; }
    .evaluation-table td { white-space:normal; }

    .reconstruction-controls { display:flex; flex-wrap:wrap; gap:12px; align-items:end; margin:12px 0; }
    .reconstruction-controls label { flex:1 1 135px; min-width:0; max-width:420px; margin:0; }
    .reconstruction-controls select, .reconstruction-controls input { display:block; width:100%; margin-top:5px; }
    .reconstruction-actions { display:flex; flex-wrap:wrap; gap:8px; align-items:stretch; }
    .reconstruction-actions button { width:auto; }
    .reconstruction-svg { display:block; width:100%; height:clamp(300px, 70vh, 820px); background:#faf9f4; border:1px solid var(--line); cursor:grab; touch-action:none; user-select:none; }
    .reconstruction-svg [data-voxel]:hover { stroke:var(--ink); stroke-width:1.5; }
    .reconstruction-svg [data-selected="true"] { stroke:var(--highlight); stroke-width:1.8; }
    .reconstruction-legend { display:flex; gap:8px 14px; flex-wrap:wrap; margin:12px 0 0; font-size:12px; color:var(--muted); }
    .reconstruction-svg [data-prospect]:hover { stroke:#92400e; stroke-width:2; }
    .reconstruction-svg [data-prospect][data-active="true"] { stroke:#92400e; stroke-width:2; fill-opacity:.4; }
    .evidence-score { display:inline-block; border:1px solid var(--line); padding:3px 8px; font-size:13px; font-weight:650; }
    .evidence-score[data-level="high"] { color:#166534; background:#f0fdf4; }
    .evidence-score[data-level="moderate"] { color:#854d0e; background:#fffbeb; }
    .evidence-score[data-level="limited"] { color:#7c2d12; background:#fff7ed; }
    .evidence-breakdown { margin:10px 0; font-size:12px; }
    .evidence-breakdown summary { cursor:pointer; color:var(--ink); }
    .evidence-breakdown .observation-table { min-width:0; margin:6px 0; }
    .prospect-observations { margin-top:8px; font-size:12px; line-height:1.5; }
    .prospect-observations summary { cursor:pointer; color:var(--ink); }
    .prospect-observations ul { margin:7px 0; padding-left:18px; max-height:180px; overflow:auto; }
    .reconstruction-legend span { display:inline-flex; align-items:center; gap:5px; }
    .reconstruction-legend i { width:13px; height:13px; display:inline-block; border:1px solid var(--line); }
    #mineralResultsMetrics { grid-template-columns: repeat(3, minmax(0, 1fr)); }
    @media (max-width: 520px) {
      #mineralResultsMetrics { grid-template-columns: minmax(0, 1fr); }
    }
    .zone-card { border-top:1px solid var(--line); border-left:3px solid var(--zone-color); padding:15px 17px; margin-bottom:12px; background:var(--paper); overflow-wrap:anywhere; }
    .zone-card h3 { margin:0 0 5px; }
    .zone-heading { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:10px 18px; }
    .zone-heading > div:first-child { flex:1 1 260px; min-width:0; }
    .zone-confidence { display:flex; flex-direction:column; align-items:flex-start; gap:4px; }
    .zone-summary { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:12px; margin:14px 0 12px; }
    .zone-summary > div { min-width:0; padding:10px 12px; background:var(--surface); border:1px solid var(--line); }
    .zone-summary dt { color:var(--muted); font-size:12px; }
    .zone-summary dd { margin:5px 0 0; color:var(--ink); font-size:16px; font-weight:650; font-variant-numeric:tabular-nums; }
    .zone-details { margin-top:12px; padding-top:10px; border-top:1px solid var(--line); font-size:13px; }
    .zone-details > summary { cursor:pointer; color:var(--ink); font-weight:600; }
    .zone-details > summary:hover { color:var(--accent); }
    .zone-details-content { padding-top:5px; }
    @media (max-width: 680px) {
      .zone-summary { grid-template-columns:minmax(0,1fr); gap:6px; }
    }
    .zone-card p { margin:8px 0; font-size:13px; line-height:1.6; }
    .zone-card button { width:auto; }
    .zone-tag { display:inline-block; padding:3px 7px; background:var(--surface-muted); color:var(--ink); font-size:11px; margin:2px 4px 2px 0; }
'''

RECONSTRUCTION_HTML = r'''
      <div class="expedition-heading">
        <div><h2>Восстановленная геологическая модель</h2></div>
        <div class="reconstruction-actions">
          <button id="downloadReconstructedMap" class="primary-button hidden">Скачать карту · JSON</button>
          <button id="downloadRecognition">Скачать результаты · JSON</button>
        </div>
      </div>
      <div id="reconstructionMissing" class="empty-card"><p>Объёмная модель ещё не построена.</p></div>
      <div id="reconstructedModel" class="hidden">
        <div class="panel-card reconstruction-panel">
          <div class="reconstruction-controls">
            <label>Ископаемое<select id="reconstructionMineral"><option value="">Все ископаемые</option></select></label>
            <label>Поддержка наблюдениями<select id="reconstructionEvidence"><option value="all" selected>Все результаты</option><option value="interpolated">Без прогноза формы</option><option value="observed">Только положительные пробы</option><option value="prospective">Только перспективные участки</option></select></label>
            <div class="reconstruction-actions">
              <button id="reconstructionRotateLeft" type="button">↺ Повернуть</button>
              <button id="reconstructionRotateRight" type="button">Повернуть ↻</button>
              <button id="reconstructionResetView" type="button">Сбросить ракурс</button>
            </div>
          </div>
          <svg id="reconstructionSvg" class="reconstruction-svg" viewBox="0 0 760 490" role="img" aria-label="Рудные зоны. Перетаскивайте мышью для вращения, колесом меняйте масштаб."></svg>
          <div id="reconstructionLegend" class="reconstruction-legend"></div>
          <div id="reconstructionProspectDetail" class="selection-detail hidden"></div>
        </div>
        __QUALITY_REPORTS_HTML__
      </div>
'''

MINERALS_PANEL = r'''
  <section id="mineralsPanel" class="workspace-page hidden" role="tabpanel" aria-labelledby="tab-minerals">
    <div id="mineralsEmpty" class="empty-card"><h2>Найденные ископаемые</h2><p>Новая карта ещё не построена. Нажмите «Распознать карту» на вкладке 04.</p></div>
    <div id="mineralsContent" class="hidden">
      <div class="expedition-heading"><div><h2>Найденные ископаемые</h2></div>
      </div>
      <div id="mineralResultsMetrics" class="metric-grid"></div>
      <div class="panel-card">
        <div class="profile-heading"><h3>Выделенные рудные зоны</h3><select id="mineralResultsFilter" aria-label="Фильтр ископаемых"><option value="">Все ископаемые</option></select></div>
        <div id="mineralZoneList" style="margin-top:14px"></div>
      </div>
      <div class="panel-card" style="margin-top:18px">
        <h3>Перспективные участки без прямого подтверждения</h3>
        <div class="table-scroll"><table class="observation-table"><thead><tr><th>Участок</th><th>X / Y, м</th><th>Поддержка / индекс</th><th>Площадь проекции, м²</th><th>Наблюдения</th></tr></thead><tbody id="prospectiveAreaList"></tbody></table></div>
        <details id="subsurfaceHypotheses" class="evidence-breakdown hidden" style="margin-top:12px"><summary id="subsurfaceHypothesesTitle">Неподтверждённые интервалы скважин</summary><div id="subsurfaceHypothesesList" class="table-scroll"></div></details>
      </div>
    </div>
  </section>
'''

RECONSTRUCTION_SCRIPT = r'''
      function renderReconstruction(result) {
        const model = result?.reconstructed_map;
        if (!model) return;
        element('reconstructedModel').classList.remove('hidden');
        element('reconstructionMissing').classList.add('hidden');
        element('downloadReconstructedMap').classList.remove('hidden');
        element('mineralsEmpty').classList.add('hidden');
        element('mineralsContent').classList.remove('hidden');
        const d = model.dimensions, s = model.summary, zones = model.mineral_zones, prospects = model.prospective_areas??[];
        const nx = d.width_cells, ny = d.height_cells, nz = d.depth_cells, plane = nx*ny;
        const dx = d.cell_size_x_m, dy = d.cell_size_y_m, dz = d.depth_step_m;
        const numberFormat = new Intl.NumberFormat('ru-RU', {maximumFractionDigits: 2});
        const fmt = value => numberFormat.format(Number(value));
        const quantity = value => value == null || !Number.isFinite(value) ? 'н/д' : fmt(value);
        const componentMass = value => value == null || !Number.isFinite(value) ? 'н/д' :
          value === 0 || value >= 1 ? fmt(value)+' т' :
          value >= .001 ? fmt(value*1000)+' кг' : Number(value*1e6).toLocaleString('ru-RU',{maximumFractionDigits:3})+' г';
        const gradeText = resources => resources?.average_grade == null ? 'н/д' :
          Number(resources.average_grade).toLocaleString('ru-RU',{maximumFractionDigits:6})+' '+escape(resources.grade_unit);
        const assessmentLevels = {high:'высокий',moderate:'средний',limited:'ограниченный'};
        const assessmentFamilies = {assay:'Лабораторные анализы',geology:'Геологические признаки',core:'Керн: плотность и пористость',soil:'Почвенная геохимия',magnetic:'Магнитные измерения',radiometry:'Радиометрия',terrain:'Рельеф и обнажения',geochemistry:'Геохимия'};
        const assessmentStatuses = {missing:'Нет данных',not_applicable:'Неприменимо',supporting:'Поддерживает',observed_without_confirmation:'Измерено, подтверждения нет',neutral:'Нейтрально',contradicting:'Противоречит'};
        const assessmentConflicts = {incompatible_lithology:'Несоответствие пород модели',incompatible_core:'Несовместимые свойства керна',laboratory_warning:'Предупреждение лабораторного контроля по компоненту',laboratory_fail:'Ошибка лабораторного контроля по компоненту'};
        const forecastBlockers = {no_direct_assay:'нет прямого анализа',insufficient_index:'недостаточный индекс',strong_conflict:'существенное противоречие',unreliable_samples:'предупреждения контроля проб',no_geological_basis:'нет геологического обоснования формы'};
        const scoreBadge = a => a?.score==null?'': '<span class="evidence-score" data-assessment-index="'+fmt(a.score)+'" data-level="'+escape(a.level)+'">'+fmt(a.score)+' / 100 · '+escape(assessmentLevels[a.level]??a.level)+'</span>';
        const scoreText = a => a?.score==null?'н/д':fmt(a.score)+' / 100';
        function intervalAssessment(t){
          const a=t.assessment;if(!a)return '';
          return '<details class="evidence-breakdown"><summary>'+escape(t.target_id)+' · '+escape(t.site_id)+' '+fmt(t.from_m)+'–'+fmt(t.to_m)+' м · '+scoreText(a)+'</summary>'+
            '<p>Полнота применимых методов: '+scoreText({score:a.coverage_score})+' · Качество проб: '+fmt(a.assay_quality*100)+' / 100 · Прогноз формы: '+(a.forecast_allowed?'допустим по индексу':'ограничен: '+(a.forecast_blockers??[]).map(k=>escape(forecastBlockers[k]??k)).join(', '))+'</p>'+
            '<div class="table-scroll"><table class="observation-table"><thead><tr><th>Признак</th><th>Вклад / вес</th><th>Статус</th></tr></thead><tbody>'+a.components.map(p=>'<tr><td>'+escape(assessmentFamilies[p.family]??p.family)+'</td><td>'+(p.applicable?fmt(p.points)+' / '+fmt(p.weight):'—')+'</td><td>'+escape(assessmentStatuses[p.status]??p.status)+'</td></tr>').join('')+'</tbody></table></div>'+
            '<p>Штрафы: '+(a.conflicts.length?a.conflicts.map(c=>escape(assessmentConflicts[c.kind]??c.kind)+' (−'+fmt(c.penalty_points)+')').join(' · '):'нет')+'</p></details>';
        }
        function zoneAssessment(z){
          const a=z.assessment;if(!a)return '';
          return '<p><strong>Наличие:</strong> '+scoreText({score:a.occurrence_score})+' · <strong>Поддержка границ:</strong> '+scoreText({score:a.spatial_score})+' · <strong>Полнота методов:</strong> '+scoreText({score:a.coverage_score})+'<br>Независимых участков: '+fmt(a.independent_sites)+' · Смешанных ячеек с положительными и отрицательными пробами: '+fmt(a.mixed_sample_cells)+'</p>'+
            '<p class="muted">Индекс обоснованности — расчётный балл, а не вероятность. Поддержка границ учитывает независимые участки и долю непосредственно опробованных ячеек.</p>'+
            (a.conflict_kinds.length?'<p>Ограничения: '+a.conflict_kinds.map(k=>escape(assessmentConflicts[k]??k)).join(' · ')+'</p>':'')+
            '<details class="evidence-breakdown"><summary>Вклад наблюдений в оценку</summary>'+(z.measured_intervals||[]).map(intervalAssessment).join('')+'</details>';
        }
        const densitySource = {measured_core:'измерения плотности керна',interpolated_core:'локальная интерполяция плотности',mixed_local:'комбинация локальных источников',rock_catalog:'справочник пород',unavailable:'нет данных о плотности'};
        const scenarioNames={lower:'Нижняя',base:'Базовая',upper:'Верхняя'};
        const fractionText = value => value==null?'н/д':fmt(value*100)+'%';
        const scenarioRows = (r, prefix='') => Object.entries(r?.scenarios??{}).map(([key,v])=>'<tr data-resource-scenario="'+escape(key)+'">'+prefix+'<td>'+escape(scenarioNames[key]??key)+'</td><td>'+quantity(v.volume_m3)+'</td><td>'+fractionText(r.block_volume_m3>0?v.volume_m3/r.block_volume_m3:0)+'</td><td>'+quantity(v.ore_mass_t)+'</td><td>'+componentMass(v.component_mass_t)+'</td></tr>').join('');
        const resourceSummary = resources => {
          if(!resources)return '<p class="muted">Оценка объёма и массы недоступна.</p>';
          const metric = (label,value) => '<div><dt>'+label+'</dt><dd>'+value+'</dd></div>';
          return '<dl class="zone-summary">'+
            metric('Оценочный объём',quantity(resources.volume_m3)+(resources.volume_m3==null?'':' м³'))+
            metric('Масса минерализованной породы',quantity(resources.ore_mass_t)+(resources.ore_mass_t==null?'':' т'))+
            metric('Масса компонента',componentMass(resources.component_mass_t))+'</dl>';
        };
        const resourceDetails = resources => {
          if(!resources)return '<p class="muted">Для оценки массы пересчитайте распознавание.</p>';
          return '<p><strong>Модельное среднее содержание:</strong> '+gradeText(resources)+
            '<br><strong>Средняя плотность:</strong> '+quantity(resources.density_t_m3)+(resources.density_t_m3==null?'':' т/м³')+
            ' ('+escape(densitySource[resources.density_source]||'нет данных')+')'+
            '<br><strong>Объём по пересечённым пробами ячейкам:</strong> '+quantity(resources.observed_cells_volume_m3)+' м³ · <strong>Объём интерполированных ячеек:</strong> '+quantity(resources.interpolated_cells_volume_m3)+' м³ · <strong>Объём гипотезы формы:</strong> '+quantity(resources.forecast_cells_volume_m3??0)+' м³</p>'+ (resources.scenarios?'<p><strong>Полный объём блоков:</strong> '+quantity(resources.block_volume_m3)+' м³ · <strong>Базовое заполнение:</strong> '+fractionText(resources.fill_fraction)+' · <strong>Покрытие данными плотности:</strong> '+fractionText(resources.density_coverage_fraction)+'</p><div class="table-scroll"><table class="observation-table"><thead><tr><th>Сценарий</th><th>Объём, м³</th><th>Заполнение</th><th>Масса породы, т</th><th>Масса компонента</th></tr></thead><tbody>'+scenarioRows(resources)+'</tbody></table></div>':'');
        };
        const coords = i => [i%nx, Math.floor(i/nx)%ny, Math.floor(i/plane)];
        const ore = new Map();
        for (const zone of zones) for (const [i,status] of zone.cells) {
          if (!ore.has(i)) ore.set(i, []);
          ore.get(i).push({zone,status});
        }
        const blockResources = new Map(zones.map(z=>[z.zone_id,new Map((z.resources?.block_estimates??[]).map(b=>[b.cell_index,b]))]));
        const minerals = [...new Map(zones.map(z => [z.mineral_id,z])).values()];
        // Older exports without the summary can derive the same counts from their zones.
        const deposits = model.mineral_deposit_estimates ?? minerals.map(mineral => {
          const group = zones.filter(zone => zone.mineral_id === mineral.mineral_id);
          return {mineral_id:mineral.mineral_id, name:mineral.name, estimated_deposit_count:group.length};
        });
        const mineralOptions = '<option value="">Все ископаемые</option>' + minerals.map(z => '<option value="'+escape(z.mineral_id)+'">'+escape(z.name)+'</option>').join('');
        const filter = element('reconstructionMineral'), resultsFilter = element('mineralResultsFilter'), evidenceFilter = element('reconstructionEvidence');
        filter.innerHTML = mineralOptions;
        const fusionFields=model.prospect_fusion?.surface_fields??[];
        if(fusionFields.length&&!evidenceFilter.innerHTML.includes('value="surface_index"')){
          evidenceFilter.innerHTML += '<option value="surface_index">Карта индекса перспективности</option>';
        }
        resultsFilter.innerHTML = '<option value="">Все ископаемые</option>' + deposits.map(z => '<option value="'+escape(z.mineral_id)+'">'+escape(z.name)+' · залежей: '+z.estimated_deposit_count+'</option>').join('');
        const cards = values => values.map(([v,l]) => '<div class="metric-card"><strong>'+escape(v)+'</strong><span>'+escape(l)+'</span></div>').join('');
        element('mineralResultsMetrics').innerHTML = cards([[s.mineral_types,'видов ископаемых'],[s.estimated_deposit_count ?? s.mineral_zone_count,'предполагаемых залежей'],[prospects.length,'перспективных участков']]);
        const svg = element('reconstructionSvg');
        const supportLabels = {'-1':'Выше оценённой поверхности','0':'Нет данных','1':'Интерполировано','2':'Пересекает наблюдение'};
        let selectedVoxel = null, selectedProspect = null;
        const prospectFamilies = {geochemistry:'Геохимия',magnetic:'Магнитные измерения',radiometry:'Радиометрия',geology:'Геологические признаки'};
        const prospectMethods = {soil_geochemistry:'Почвенные пробы',surface_magnetic:'Магнитная съёмка',surface_gamma:'Гамма-съёмка',downhole_gamma:'Гамма-каротаж',downhole_magnetic:'Магнитный каротаж',outcrop:'Обнажения пород',observed_fault:'Наблюдаемый разлом',observed_contact:'Контакт пород',terrain_depression:'Рельеф',reconstructed_lithology:'Восстановленная литология'};
        const prospectMethodsText = area => area.methods.map(m=>prospectMethods[m]??m).join(', ');
        const prospectFamilyText = area => area.families.map(m=>prospectFamilies[m]??m).join(', ');
        const showProspects = () => evidenceFilter.value!=='surface_index'&&(evidenceFilter.value==='prospective' || (!filter.value && !['observed','interpolated'].includes(evidenceFilter.value)));
        function drawProspectDetail() {
          const el=element('reconstructionProspectDetail'), area=prospects.find(p=>p.prospect_id===selectedProspect);
          el.classList.toggle('hidden',!area || !showProspects());
          el.textContent=area?area.prospect_id+' · '+(area.hypothesis?.name?area.hypothesis.name+' (гипотеза) · ':'')+prospectFamilyText(area)+' · '+area.max_coincident_families+' поддерживающих семейств · индекс '+scoreText(area.assessment)+' · глубина и запасы не определены':'';
        }
        function matching(i) {
          if(['prospective','surface_index'].includes(evidenceFilter.value))return [];
          return (ore.get(i)||[]).filter(({zone,status}) => (!filter.value || zone.mineral_id===filter.value) && (evidenceFilter.value==='observed'?status===2:evidenceFilter.value==='interpolated'?status!==3:true));
        }
        const legend = (color,label) => '<span><i style="background:'+escape(color)+'"></i>'+escape(label)+'</span>';
        function cellTitle(i) {
          const [x,y,z] = coords(i), r = model.rock_catalog[model.lithology[i]-1];
          const info = ['X: '+fmt(x*dx)+'–'+fmt((x+1)*dx)+' м · Y: '+fmt(y*dy)+'–'+fmt((y+1)*dy)+' м',
            'Высота: '+fmt(d.top_elevation_m-(z+1)*dz)+'…'+fmt(d.top_elevation_m-z*dz)+' м',
            'Порода: '+(r?.name || 'не определена'), 'Основание: '+supportLabels[model.lithology_support[i]]];
          const finds = (ore.get(i)||[]).map(({zone,status}) => zone.analyte+' · '+zone.zone_id+' · индекс зоны '+scoreText(zone.assessment)+' · '+(status===2?'положительная проба пересекает ячейку':status===1?'интерполяция между участками':'гипотеза формы (не подтверждена пробой)'));
          const local=(ore.get(i)||[]).flatMap(({zone})=>{const b=blockResources.get(zone.zone_id)?.get(i);return b?[zone.analyte+' · заполнение '+fractionText(b.fill_fraction.base)+' · содержание '+fmt(b.grade.base)+' '+zone.unit+' · плотность '+quantity(b.density_t_m3?.base)+' т/м³ · объём '+quantity(b.scenarios.base.volume_m3)+' м³']:[];});
          return escape(info.concat(finds,local).join('\n'));
        }
        // Match the true-map controls, but render only cells assigned to mineral zones.
        const defaultAngle = -Math.PI / 4;
        let angle = defaultAngle, zoom = 1, drag = null, suppressClick = false;
        const width = d.width_m, height = d.height_m, depth = nz * dz;
        function volumeProjection() {
          const sin = Math.sin(angle), cos = Math.cos(angle);
          const tilt = 0.46, vertical = Math.sqrt(1 - tilt * tilt);
          const raw = (x,y,z) => {
            const cx=x-width/2, cy=y-height/2;
            const rx=cx*cos-cy*sin, ry=cx*sin+cy*cos;
            return {x:rx,y:ry*tilt+z*vertical,depth:ry*vertical-z*tilt};
          };
          const corners=[];
          for(const x of [0,width]) for(const y of [0,height]) for(const z of [0,depth]) corners.push(raw(x,y,z));
          const minX=Math.min(...corners.map(p=>p.x)), maxX=Math.max(...corners.map(p=>p.x));
          const minY=Math.min(...corners.map(p=>p.y)), maxY=Math.max(...corners.map(p=>p.y));
          const scale=Math.min(690/(maxX-minX),420/(maxY-minY))*zoom;
          const point=(x,y,z)=>{const p=raw(x,y,z);return {x:380+(p.x-(minX+maxX)/2)*scale,y:245+(p.y-(minY+maxY)/2)*scale,depth:p.depth};};
          return {point,sin,cos};
        }
        function drawVolume(preferredZone=null) {
          const {point,sin,cos}=volumeProjection();
          // A wireframe marks the surveyed extent without rendering any host-rock voxels.
          const outline=[];
          function edge(a,b) {
            const p=point(...a), q=point(...b);
            outline.push('<line x1="'+p.x+'" y1="'+p.y+'" x2="'+q.x+'" y2="'+q.y+'"/>');
          }
          for(const z of [0,depth]) {
            edge([0,0,z],[width,0,z]);edge([width,0,z],[width,height,z]);
            edge([width,height,z],[0,height,z]);edge([0,height,z],[0,0,z]);
          }
          for(const x of [0,width]) for(const y of [0,height]) edge([x,y,0],[x,y,depth]);
          let out='<g data-model-outline="true" fill="none" stroke="#b3b2a4" stroke-width=".8" pointer-events="none">'+outline.join('')+'</g>';
          const faces=[];
          function addFace(vertices,fill,opacity,i,title,status) {
            const points=vertices.map(p=>point(...p));
            faces.push({points,fill,opacity,i,title,status,depth:points.reduce((sum,p)=>sum+p.depth,0)/points.length});
          }
          // Draw only the external surface of each visible connected mineral body.
          // Hidden cells do not occlude faces when the evidence filter is changed.
          const visible=new Map();
          for(const i of ore.keys()) {
            const match=matching(i).sort((a,b)=>({2:0,1:1,3:2}[a.status]??3)-({2:0,1:1,3:2}[b.status]??3))[0];
            if(match)visible.set(i,match);
          }
          function sameBody(x,y,z,zone) {
            return x>=0&&x<nx&&y>=0&&y<ny&&z>=0&&z<nz&&visible.get((z*ny+y)*nx+x)?.zone.zone_id===zone.zone_id;
          }
          for(const [i,{zone,status}] of visible) {
            const [ix,iy,iz]=coords(i), x=ix*dx,y=iy*dy,z=iz*dz, X=x+dx,Y=y+dy,Z=z+dz;
            const c=escape(zone.color), op=status===2?.98:status===1?.65:.30;
            const nearX=sin>=0?X:x, nearY=cos>=0?Y:y, title=cellTitle(i);
            if(!sameBody(ix,iy,iz-1,zone))
              addFace([[x,y,z],[X,y,z],[X,Y,z],[x,Y,z]],c,op,i,title,status);
            if(!sameBody(ix,iy+(cos>=0?1:-1),iz,zone))
              addFace([[x,nearY,z],[X,nearY,z],[X,nearY,Z],[x,nearY,Z]],c,op*.8,i,title,status);
            if(!sameBody(ix+(sin>=0?1:-1),iy,iz,zone))
              addFace([[nearX,y,z],[nearX,Y,z],[nearX,Y,Z],[nearX,y,Z]],c,op*.65,i,title,status);
          }
          if(preferredZone && !faces.some(f=>f.i===selectedVoxel&&visible.get(f.i)?.zone.zone_id===preferredZone)) {
            const selectedFace=faces.filter(f=>visible.get(f.i)?.zone.zone_id===preferredZone).sort((a,b)=>({2:0,1:1,3:2}[a.status]??3)-({2:0,1:1,3:2}[b.status]??3))[0];
            selectedVoxel=selectedFace?.i??null;
          }
          faces.sort((a,b)=>a.depth-b.depth);
          out+=faces.map(({points,fill,opacity,i,title,status})=>'<polygon points="'+points.map(p=>p.x+','+p.y).join(' ')+'" fill="'+fill+'" fill-opacity="'+opacity+'" stroke="#64748b" stroke-width=".6"'+(status===3?' stroke-dasharray="2 2"':'')+' data-support="'+status+'" data-voxel="'+i+'"'+(i===selectedVoxel?' data-selected="true"':'')+'><title>'+title+'</title></polygon>').join('');
          const visibleProspects=showProspects()?prospects:[];
          // Prospect footprints are on the reference top plane (not at an inferred depth).
          for(const area of visibleProspects) {
            const title=escape(area.prospect_id+' · '+(area.hypothesis?.name?area.hypothesis.name+' (гипотеза) · ':'')+prospectMethodsText(area)+' · проекция X/Y, глубина неизвестна');
            for(const i of area.surface_cells){
              const x=(i%nx)*dx,y=Math.floor(i/nx)*dy;
              const vertices=[[x,y,0],[x+dx,y,0],[x+dx,y+dy,0],[x,y+dy,0]].map(p=>point(...p));
              const path='M '+vertices.map(p=>p.x+','+p.y).join(' L ')+' Z';
              out+='<path d="'+path+'" fill="#f59e0b" fill-opacity=".2" stroke="#b45309" stroke-width="1.2" stroke-dasharray="4 2" data-prospect="'+escape(area.prospect_id)+'"'+(selectedProspect===area.prospect_id?' data-active="true"':'')+'><title>'+title+'</title></path>';
            }
          }
          if(evidenceFilter.value==='surface_index'){
            for(let i=0;i<plane;i++){
              const scores=fusionFields.filter(f=>f.scores[i]!=null).sort((a,b)=>b.scores[i]-a.scores[i]);
              const winner=scores[0],score=winner?.scores[i],x=(i%nx)*dx,y=Math.floor(i/nx)*dy;
              const vertices=[[x,y,0],[x+dx,y,0],[x+dx,y+dy,0],[x,y+dy,0]].map(p=>point(...p));
              const path='M '+vertices.map(p=>p.x+','+p.y).join(' L ')+' Z';
              const title=winner?winner.mineral_name+' · индекс '+fmt(score)+' / 100 · полнота '+fmt(winner.coverage[i])+' / 100':'Нет данных';
              out+='<path d="'+path+'" fill="'+(winner?'#d97706':'#cbd5e1')+'" fill-opacity="'+(winner?(.04+.7*score/100):.15)+'" stroke="#94a3b8" stroke-width=".22" data-surface-score="'+(winner?fmt(score):'missing')+'"><title>'+escape(title)+'</title></path>';
            }
          }
          if(!faces.length&&!visibleProspects.length&&evidenceFilter.value!=='surface_index')out+='<text x="380" y="245" text-anchor="middle" fill="#64748b">Нет рудных зон для отображения</text>';
          svg.innerHTML=out;drawProspectDetail();
        }
        function drawLegend() {
          if(evidenceFilter.value==='surface_index'){
            element('reconstructionLegend').innerHTML='<span><i style="background:#d97706"></i>Индекс перспективности (0–100), не вероятность</span><span><i style="background:#cbd5e1"></i>Нет данных</span>';
            return;
          }
          element('reconstructionLegend').innerHTML=minerals.filter(z=>!filter.value||filter.value===z.mineral_id).map(z=>legend(z.color,z.analyte)).join('')+'<span><i style="background:#64748b;opacity:.98"></i>Положительная проба</span><span><i style="background:#64748b;opacity:.65"></i>Интерполяция</span><span><i style="background:#64748b;opacity:.3;border-style:dashed"></i>Гипотеза формы</span><span><i style="background:#f59e0b33;border:1px dashed #b45309"></i>Перспективный участок · проекция X/Y</span>';
        }
        filter.addEventListener('change',()=>{selectedVoxel=null;selectedProspect=null;if(['prospective','surface_index'].includes(evidenceFilter.value)&&filter.value)evidenceFilter.value='all';drawVolume();drawLegend();});
        evidenceFilter.addEventListener('change',()=>{selectedVoxel=null;selectedProspect=null;if(['prospective','surface_index'].includes(evidenceFilter.value))filter.value='';drawVolume();drawLegend();});
        element('reconstructionRotateLeft').addEventListener('click',()=>{angle-=Math.PI/8;drawVolume();});
        element('reconstructionRotateRight').addEventListener('click',()=>{angle+=Math.PI/8;drawVolume();});
        element('reconstructionResetView').addEventListener('click',()=>{angle=defaultAngle;zoom=1;drawVolume();});
        svg.addEventListener('pointerdown',event=>{
          if(event.button!==0||drag)return;
          drag={id:event.pointerId,startX:event.clientX,lastX:event.clientX,moved:false};
          suppressClick=false;
        });
        svg.addEventListener('pointermove',event=>{
          if(!drag||drag.id!==event.pointerId)return;
          if(!drag.moved&&Math.abs(event.clientX-drag.startX)<3)return;
          if(!drag.moved){drag.moved=true;svg.setPointerCapture?.(event.pointerId);svg.style.cursor='grabbing';}
          angle+=(event.clientX-drag.lastX)*.012;
          drag.lastX=event.clientX;drawVolume();
        });
        function finishDrag(event) {
          if(!drag||drag.id!==event.pointerId)return;
          suppressClick=drag.moved;drag=null;svg.style.cursor='grab';
          if(svg.hasPointerCapture?.(event.pointerId))svg.releasePointerCapture(event.pointerId);
        }
        svg.addEventListener('pointerup',finishDrag);
        svg.addEventListener('pointercancel',finishDrag);
        svg.addEventListener('lostpointercapture',finishDrag);
        svg.addEventListener('pointerleave',event=>{if(drag&&!drag.moved)finishDrag(event);});
        svg.addEventListener('wheel',event=>{
          event.preventDefault();zoom=Math.max(.55,Math.min(1.8,zoom*(event.deltaY>0?.92:1.08)));drawVolume();
        },{passive:false});
        svg.addEventListener('click',event=>{
          if(suppressClick){suppressClick=false;return;}
          const prospect=event.target.closest('[data-prospect]');
          if(prospect){selectedProspect=prospect.dataset.prospect;selectedVoxel=null;drawVolume();return;}
          const v=event.target.closest('[data-voxel]');
          if(v){selectedProspect=null;selectedVoxel=Number(v.dataset.voxel);drawVolume();}
        });
        const labels={host_rock:'Вмещающая порода',observed_fault:'Разлом',steep_fault:'Крутой разлом',observed_contact:'Контакт пород',intrusive_rock:'Интрузия',compatible_core_properties:'Плотность и пористость',adjacent_positive_samples:'Смежные положительные пробы',nearby_soil_anomaly:'Почвенная аномалия',terrain_bauxite_depression:'Рельеф',terrain_exposed_host:'Обнажение',geophysics_magnetic:'Магнитная аномалия',geophysics_gamma:'Гамма-аномалия',downhole_gamma_anomaly:'Гамма-каротаж',downhole_magnetic_anomaly:'Магнитный каротаж'};
        function drawResults(){
          const list=zones.filter(z=>!resultsFilter.value||z.mineral_id===resultsFilter.value).sort((a,b)=>(b.assessment?.score??0)-(a.assessment?.score??0));
          element('mineralZoneList').innerHTML=list.length?list.map(z=>{
            const b=z.bounds_m;
            const confidence=z.assessment?.score==null?'':'<div class="zone-confidence"><span class="muted">Индекс обоснованности</span>'+scoreBadge(z.assessment)+'</div>';
            return '<article class="zone-card" style="--zone-color:'+escape(z.color)+'">'+
              '<div class="zone-heading"><div><h3>'+escape(z.name)+' · '+escape(z.analyte)+'</h3><div class="muted">'+escape(z.zone_id)+'</div></div>'+
              confidence+'<button type="button" data-zone="'+escape(z.zone_id)+'">Показать на карте</button></div>'+
              resourceSummary(z.resources)+
              '<details class="zone-details"><summary>Подробности расчёта и наблюдений</summary><div class="zone-details-content">'+
              '<p><strong>Участки наблюдений:</strong> '+escape(z.sites.join(', '))+'</p>'+zoneAssessment(z)+
              '<p><strong>Пиковое измеренное содержание:</strong> '+fmt(z.peak_measured_grade)+' '+escape(z.unit)+' (порог '+fmt(z.threshold)+')<br>'+
              '<strong>Пробы:</strong> '+z.sample_count+' · <strong>Ячейки:</strong> '+z.observed_cell_count+' по наблюдениям, '+z.interpolated_cell_count+' по интерполяции, '+(z.forecast_cell_count??0)+' по гипотезе формы<br>'+
              '<strong>Оценённые границы зоны:</strong> X '+b.x.map(fmt).join('–')+' м, Y '+b.y.map(fmt).join('–')+' м, отметки '+b.elevation.map(fmt).join('…')+' м</p>'+
              resourceDetails(z.resources)+
              '<p><strong>Измеренные интервалы:</strong> '+(z.measured_intervals||[]).map(t=>escape(t.site_id)+' '+fmt(t.from_m)+'–'+fmt(t.to_m)+' м вдоль траектории').join(' · ')+'</p>'+
              '<p>'+z.signals.map(x=>'<span class="zone-tag">'+escape(labels[x]||x)+'</span>').join('')+'</p></div></details></article>';
          }).join(''):'<p class="muted">Нет выделенных зон для выбранного компонента.</p>';
        }
        resultsFilter.addEventListener('change',drawResults);
        element('mineralZoneList').addEventListener('click',event=>{
          const button=event.target.closest('[data-zone]'); if(!button)return;
          const z=zones.find(z=>z.zone_id===button.dataset.zone); if(!z)return;
          filter.value=z.mineral_id;selectedProspect=null;
          if(['prospective','surface_index'].includes(evidenceFilter.value))evidenceFilter.value='all';
          selectedVoxel=z.cells.find(c=>c[1]===2)?.[0]??z.cells[0][0];drawVolume(z.zone_id);drawLegend();element('tab-recognized').click();
        });
        element('prospectiveAreaList').innerHTML=prospects.length?prospects.map(area=>{
          const details=area.evidence.map(e=>'<li>'+escape(prospectMethods[e.method]??e.method)+' · '+escape(e.observation_id)+(e.site_id?' · '+escape(e.site_id):'')+(e.analyte?' · '+escape(e.analyte):'')+(e.measured_from_m!=null?' · '+fmt(e.measured_from_m)+'–'+fmt(e.measured_to_m)+' м по скважине':'')+(e.qc_warning?' · предупреждение контроля качества':'')+'</li>').join('');
          return '<tr data-prospect-row="'+escape(area.prospect_id)+'"><td><strong>'+escape(area.prospect_id)+'</strong><br>'+ (area.priority==='higher'?'Повышенный приоритет':'На проверку')+(area.hypothesis?'<br><span class="muted">Гипотеза: '+escape(area.hypothesis.name)+'</span>':'')+'</td><td>'+area.center_xy_m.map(fmt).join(' / ')+'</td><td>'+fmt(area.max_coincident_families)+' · '+escape(prospectFamilyText(area))+'<br>'+scoreBadge(area.assessment)+'</td><td>'+fmt(area.footprint_area_m2)+'</td><td>'+escape(prospectMethodsText(area))+(area.assessment?'<details class="evidence-breakdown"><summary>Вклад признаков</summary><ul>'+area.assessment.components.map(c=>'<li>'+escape(assessmentFamilies[c.family]??c.family)+' · '+fmt(c.points)+' / '+fmt(c.weight)+' · '+escape(c.observation_id)+(c.status?' · '+escape(assessmentStatuses[c.status]??c.status):'')+(c.penalty_points?' · штраф '+fmt(c.penalty_points):'')+'</li>').join('')+'</ul></details>':'')+'<details class="prospect-observations"><summary>Источники ('+area.evidence.length+')</summary><ul>'+details+'</ul></details><button type="button" data-show-prospect="'+escape(area.prospect_id)+'">Показать на карте</button></td></tr>';
        }).join(''):'<tr><td colspan="5">Нет участков, прошедших критерии перспективности.</td></tr>';
        const subsurface=model.prospect_fusion?.subsurface_hypotheses??[];
        const uniqueIntervals=new Map();
        for(const h of subsurface){
          const key=h.mineral_id+'|'+h.hole_id+'|'+h.sample_id;
          if(!uniqueIntervals.has(key))uniqueIntervals.set(key,h);
        }
        element('subsurfaceHypotheses').classList.toggle('hidden',!uniqueIntervals.size);
        if(uniqueIntervals.size){
          element('subsurfaceHypothesesTitle').textContent='Неподтверждённые интервалы скважин ('+uniqueIntervals.size+')';
          element('subsurfaceHypothesesList').innerHTML='<table class="observation-table"><thead><tr><th>Гипотеза</th><th>Скважина / проба</th><th>Интервал по стволу, м</th><th>Индекс</th></tr></thead><tbody>'+[...uniqueIntervals.values()].map(h=>'<tr><td>'+escape(h.mineral_name)+'</td><td>'+escape(h.hole_id)+' / '+escape(h.sample_id)+'</td><td>'+fmt(h.from_m)+'–'+fmt(h.to_m)+'</td><td>'+scoreBadge(h.assessment)+'</td></tr>').join('')+'</tbody></table>';
        }
        element('prospectiveAreaList').addEventListener('click',event=>{
          const b=event.target.closest('[data-show-prospect]');if(!b)return;
          selectedProspect=b.dataset.showProspect;selectedVoxel=null;filter.value='';evidenceFilter.value='prospective';drawVolume();drawLegend();element('tab-recognized').click();
        });
        element('downloadReconstructedMap').addEventListener('click',()=>download(JSON.stringify(model,null,2),'reconstructed_map.json','application/json'));
        drawVolume();drawLegend();drawResults();
      }
'''
