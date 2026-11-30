// Use exactly the same schema, validation, deduplication and metadata rules
// as the offline viewer. The server supplies the authoritative campaign.
const engine = require('./observation_import.js');
const fs = require('node:fs');
try {
  const request = JSON.parse(fs.readFileSync(0, 'utf8'));
  const {bundle, filename, selectedTable, allowedTables, rockReference, sourceKind, fileSha256, format} = request;
  const payload = request.payload ?? engine.parseText(filename, request.text, selectedTable, bundle);
  if(!payload.tables || Array.isArray(payload.tables) || typeof payload.tables!=='object' ||
     Object.values(payload.tables).some(rows=>!Array.isArray(rows)) ||
     Object.values(payload.tables).reduce((sum,rows)=>sum+rows.length,0)>100000)throw new Error('Некорректные таблицы или превышение лимита записей');
  const counts = Object.fromEntries(Object.entries(bundle.tables).map(([k,v])=>[k,v.length]));
  const result = engine.apply(bundle, payload, {allowedTables, rockReference, sourceKind, filename});
  if(result.added){
    const item=bundle.import_log.at(-1);
    item.sha256=fileSha256;item.format=format;item.validation='server';
    item.record_keys=Object.fromEntries(Object.keys(item.tables).map(table=>[table,
      bundle.tables[table].slice(counts[table]).map(row=>engine.keys[table].map(k=>row[k]))]));
  }
  process.stdout.write(JSON.stringify({ok:true,bundle,result}));
} catch(error) {
  process.stdout.write(JSON.stringify({ok:false,error:error.message}));
}
