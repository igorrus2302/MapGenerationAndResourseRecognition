"""Standalone viewer counterpart of the packed preliminary surface survey."""

SURFACE_GRID_SCRIPT = r'''
      const surfaceReadingViews = new Map();
      function surfaceReadingPage(grid, table, encoded, page, size) {
        if (!surfaceReadingViews.has(table)) {
          const bytes = Uint8Array.from(atob(encoded), character => character.charCodeAt(0));
          surfaceReadingViews.set(table, new DataView(bytes.buffer));
        }
        const view = surfaceReadingViews.get(table);
        const field = grid.channels[table].field;
        const start = page * size;
        const end = Math.min(start + size, grid.point_count);
        const center = (i, extent) => i * grid.spacing_m + Math.min(grid.spacing_m, extent - i * grid.spacing_m) / 2;
        const rows = [];
        for (let index = start; index < end; index++) {
          rows.push({observation_id: `MET-${index + 1}`,
            x_m: center(index % grid.columns, grid.width_m),
            y_m: center(Math.floor(index / grid.columns), grid.height_m),
            [field]: view.getFloat32(index * 4, true)});
        }
        return {rows, fields: ['observation_id', 'x_m', 'y_m', field]};
      }

      function collectDenseSurface(plan, elevation, sampled) {
        const {channels, columns, rows, spacing_m: spacing} = plan.surface_grid;
        const steps = (size, count, modelCount) => Array.from({length: count}, (_, i) => {
          const center = i * spacing + Math.min(spacing, size - i * spacing) / 2;
          const index = Math.max(0, Math.min(modelCount - 1, center / dims.cell_size_m - .5));
          const left = Math.floor(index);
          return [center, left, Math.min(modelCount - 1, left + 1), index - left];
        });
        const xs = steps(dims.width_m, columns, dims.width_cells);
        const ys = steps(dims.height_m, rows, dims.height_cells);
        const key = shape => shape.join(',');
        const shapes = Object.values(channels).flatMap(spec => [spec.preview, spec.analysis]);
        const tableRows = {}, measuredHeights = {}, analysis = {}, packedChannels = {};
        const terrainSettings = plan.methods.terrain_survey ?? {};
        const prefix = {terrain_observations: 'TER', gamma_observations: 'GAM', magnetic_observations: 'MAG'};
        const sigmaField = {gamma_observations: 'gamma_sigma_cps', magnetic_observations: 'magnetic_sigma_nt'};
        function summarize(table, shape, sums, fine) {
          const [nx,ny] = shape;
          const center = (i,n,axis) => (axis[Math.ceil(i*axis.length/n)][0]+axis[Math.ceil((i+1)*axis.length/n)-1][0])/2;
          const results = [];
          const terrain = table === 'terrain_observations';
          const at = (x,y) => x<0 || x>=nx || y<0 || y>=ny ? null : sums[y*nx+x][0]/sums[y*nx+x][2];
          for (let i=0; i<sums.length; i++) {
            const [total, variance, count] = sums[i], x = i%nx, y = Math.floor(i/nx);
            const mx = center(x,nx,xs), my = center(y,ny,ys), value = total/count;
            const suffix = (fine ? 'A' : '')+String(i+1).padStart(4,'0');
            const row = {campaign_id:plan.campaign_id, observation_id:prefix[table]+'-'+suffix,
              x_m:mx,y_m:my,observation_method:'surface_grid_average',survey_date:plan.date};
            const uncertainty = roundMeasurement(Math.sqrt(variance)/count,6);
            if (terrain) {
              const slopes = [], reference = [];
              for (const [dx,dy,step] of [[1,0,dims.width_m/nx],[0,1,dims.height_m/ny]]) {
                const left = at(x-dx,y-dy), right = at(x+dx,y+dy);
                if (left!==null && right!==null) {
                  slopes.push((right-left)/(2*step));
                  const a = at(x-2*dx,y-2*dy), b = at(x+2*dx,y+2*dy);
                  reference.push(a!==null && b!==null ? (a+b)/2 : (left+right)/2);
                } else if (left!==null) slopes.push((value-left)/step);
                else if (right!==null) slopes.push((right-value)/step);
              }
              const slope = slopes.length ? roundMeasurement(Math.atan(Math.hypot(...slopes))*180/Math.PI,3) : null;
              const relief = reference.length ? roundMeasurement(value-reference.reduce((a,b)=>a+b,0)/reference.length,3) : null;
              const kind = slope===null ? 'undetermined' : slope>=terrainSettings.slope_threshold_deg ? 'slope'
                : relief!==null && Math.abs(relief)>=terrainSettings.local_relief_threshold_m ? (relief>0?'hill':'depression') : 'flat';
              Object.assign(row,{surface_elevation_m:roundMeasurement(value,3),elevation_uncertainty_m:uncertainty,
                slope_deg:slope,local_relief_m:relief,terrain_type:kind});
            } else {
              const heights = measuredHeights[key(shape)];
              const surface = heights ? heights[i][0]/heights[i][2] : elevation(sampled({position:[mx,my]}));
              Object.assign(row,{station_id:'GEO-'+suffix,surface_elevation_m:roundMeasurement(surface,3),position_uncertainty_m:0,
                [channels[table].field]:roundMeasurement(value,4),[sigmaField[table]]:uncertainty});
            }
            results.push(row);
          }
          return results;
        }
        for (const [table, spec] of Object.entries(channels)) {
          const terrain = table === 'terrain_observations';
          const source = [];
          for (const cell of cells) source[cell.y_index*dims.width_cells+cell.x_index] = terrain ? elevation(cell) : cell.geophysical_fields[spec.field];
          const selected = terrain ? shapes : [spec.preview,spec.analysis];
          const sums = Object.fromEntries([...new Map(selected.map(s=>[key(s),s])).values()].map(([nx,ny])=>[
            key([nx,ny]),Array.from({length:nx*ny},()=>[0,0,0])]));
          const targets = Object.entries(sums).map(([name, values])=>{
            const [nx,ny] = name.split(',').map(Number);
            return {values,nx,ny,xBins:xs.map((_,x)=>Math.floor(x*nx/columns))};
          });
          const bytes = new Uint8Array(columns*rows*4), view = new DataView(bytes.buffer);
          const mod = 2147483647, baseVariance = spec.sigma ** 2;
          let state = spec.seed;
          for (let y=0;y<rows;y++) {
            const [,a,b,wy] = ys[y];
            const row = Array.from({length:dims.width_cells},(_,x)=>{
              const va = source[a*dims.width_cells+x], vb = source[b*dims.width_cells+x];
              return va+(vb-va)*wy;
            });
            for (const target of targets) target.offset = Math.floor(y*target.ny/rows)*target.nx;
            for (let x=0;x<columns;x++) {
              const [,left,right,wx] = xs[x];
              const signal = row[left]+(row[right]-row[left])*wx;
              const variance = baseVariance+(spec.counting_time_s ? signal/spec.counting_time_s : 0);
              let value = signal;
              if (variance) {
                state = state*16807%mod;
                const u = state/mod;
                state = state*16807%mod;
                value += Math.sqrt(-2*variance*Math.log(u))*Math.cos(2*Math.PI*state/mod);
              }
              if (table === 'gamma_observations') value = Math.max(0,value);
              value = Math.fround(value);
              view.setFloat32(4*(y*columns+x),value,true);
              for (const target of targets) {
                const item = target.values[target.offset+target.xBins[x]];
                item[0]+=value;item[1]+=variance;item[2]++;
              }
            }
          }
          const chunks = [];
          for (let offset=0;offset<bytes.length;offset+=32768) chunks.push(String.fromCharCode(...bytes.subarray(offset,offset+32768)));
          packedChannels[table] = {field:spec.field,values:btoa(chunks.join(''))};
          if (terrain) Object.assign(measuredHeights,sums);
          tableRows[table] = summarize(table,spec.preview,sums[key(spec.preview)],false);
          analysis[table] = summarize(table,spec.analysis,sums[key(spec.analysis)],true);
        }
        const previewIds = Object.fromEntries(Object.entries(tableRows).map(([name, observations])=>[
          name,observations.map(row=>row.observation_id)]));
        return {tables:tableRows,grid:{...plan.surface_grid,channels:packedChannels,analysis_tables:analysis,preview_ids:previewIds}};
      }
'''
