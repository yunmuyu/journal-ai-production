#!/usr/bin/env node
// One user-facing entry. Existing production-runner remains the sole executor.
import fs from 'node:fs';
import path from 'node:path';
import {spawn,spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import {mapLocalPath,readLocalJson} from './lib/local-paths.mjs';
import {configureLocal} from './scripts/configure-local.mjs';
import {fixedProductionRuntime} from './workbench/fixed-production-runtime.mjs';
import {packageCurrentDelivery} from './scripts/package-current-delivery.mjs';

const root=fileURLToPath(new URL('.',import.meta.url));
const [command,...args]=process.argv.slice(2);
if(process.platform==='linux'&&process.env.JFW_PATH_MAP_FILE)
 process.env.JFW_PATH_MAP_FILE=path.resolve(process.env.JFW_PATH_MAP_FILE);
const option=name=>{const index=args.indexOf('--'+name);return index<0?undefined:args[index+1];};
function localPath(value,base=process.cwd()){
 if(process.platform==='linux')value=mapLocalPath(value);
 if(process.platform!=='win32'&&/^(?:[a-z]:|\\\\|\/\/[^/])/i.test(value))
  throw Error('Windows 路径需在 Windows 工作机使用；在 Linux 请填写本机路径：'+value);
 return path.resolve(base,value);
}
const required=name=>{const value=option(name);if(!value||value.startsWith('--'))throw Error('missing --'+name);return localPath(value);};
function readMachineConfig(file){
 const linuxProduce=process.platform==='linux'&&command==='produce';
 const config=linuxProduce?readLocalJson(file):JSON.parse(fs.readFileSync(file,'utf8').replace(/^\uFEFF/,''));
 if(process.platform!=='win32'&&(linuxProduce||['figure-candidates','prepare-vector','prepare-route-specs','figure-agent','doctor','capacity'].includes(command))){
  for(const key of ['python','fontProfile','cacheRoot']){
   if(config[key])config[key]=localPath(config[key],path.dirname(file));
  }
 }
 if(linuxProduce){
  for(const key of ['python','fontProfile']){
   const artifact=config.runtimeLock?.[key];
   if(artifact?.path)artifact.path=localPath(artifact.path,path.dirname(file));
  }
 }
 return config;
}
function requireWindows(task){
 if(process.platform!=='win32')throw Error(task+'需在 Windows 工作机完成。');
}
async function run(script,parameters=[],env={}){
 const child=spawn(process.execPath,[path.join(root,script),...parameters],{stdio:'inherit',windowsHide:true,env:{...process.env,...env}});
 await new Promise((resolve,reject)=>{child.once('error',reject);child.once('exit',(code,signal)=>{if(signal)reject(Error('child terminated: '+signal));else{process.exitCode=code??1;resolve();}});});
}
function localPython(){
 const bundled=process.env.USERPROFILE?path.join(process.env.USERPROFILE,'.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe'):undefined;
 return process.env.JFW_PYTHON||(bundled&&fs.existsSync(bundled)?bundled:'python3');
}
try{
 if(command==='help'||!command){
  console.log('journal configure --python EXE --fonts PROFILE --data DIRECTORY --config FILE\njournal start --config FILE\njournal produce --input DIR [--output DIR] [--job job.json]\njournal produce --config FILE --request JSON\njournal inventory --input DIR --expected JSON\njournal status --config FILE\njournal doctor [--config FILE]\njournal package --config FILE --request JSON (optional current-delivery snapshot)\njournal capacity --config FILE --spec JSON --source-root DIRECTORY');
  console.log('journal dense-vectors inspect SOURCE.pdf\njournal dense-vectors apply SOURCE.pdf NEW_OUTPUT_DIR REVIEW.json');
  console.log('journal adobe-preflight PDF [PDF ...]');
  console.log('journal inventory --input DIR --expected JSON --verify-pdf');
  console.log('journal prepare-figures --input DIR --output DIR [--pairing-python EXE] [--preview-cache DIR] [--review-thumbnails DIR]');
  console.log('journal prepare-vector --config FILE --input SVG --sha256 HASH --output PDF --report JSON');
  console.log('journal prepare-route-specs --config FILE --routing FILE --selection FILE --source-root DIR --output DIR [--exclude-articles A001,A002] [--native-figures ID,ID] [--split-word-panels]');
  console.log('journal figure-agent ACTION --config FILE [agent arguments]');
  console.log('journal figure-candidates --config FILE --batch JSON --output DIR [--reuse-from DIR]');
 }else if(command==='figure-candidates'){
  const config=readMachineConfig(required('config'));
  const parameters=[config.python,'batch',required('batch'),'--profile',config.fontProfile,
   '--output',required('output'),'--record-reuse'];
  if(args.includes('--reuse-from'))parameters.push('--reuse-from',required('reuse-from'));
  if(args.includes('--cache'))parameters.push('--cache',required('cache'));
  await run('workbench/run-public-pdf.mjs',parameters);
 }else if(command==='prepare-vector'){
  const config=readMachineConfig(required('config'));
  const hash=option('sha256');
  if(!/^[a-f0-9]{64}$/i.test(hash??''))throw Error('需要填写已核对的 SVG 来源 --sha256');
  await run('workbench/run-public-pdf.mjs',[config.python,'prepare-svg-pdf',required('input'),
   '--source-sha256',hash.toLowerCase(),'--output',required('output'),'--report',required('report')]);
 }else if(command==='prepare-route-specs'){
  if(args.includes('--split-word')||args.includes('--split-word-panels'))requireWindows('Word 子图拆分取源');
  const config=readMachineConfig(required('config'));
  const parameters=[path.join(root,'scripts','prepare_route_specs.py'),required('routing'),
   required('selection'),required('source-root'),required('output'),
   ...(option('exclude-articles')??'').split(',').filter(Boolean),
   ...(option('native-figures')??'').split(',').filter(Boolean).map(id=>'native='+id),
   ...(args.includes('--split-word-panels')?['split-word']:[])];
  const child=spawn(config.python,parameters,{stdio:'inherit',windowsHide:true,
   env:{...process.env,PYTHONUTF8:'1',PYTHONPATH:path.join(root,'portable-production','direct-pdf'),
    JFW_ROUTE_FONT_PROFILE:config.fontProfile}});
  await new Promise((resolve,reject)=>{child.once('error',reject);child.once('exit',code=>{process.exitCode=code??1;resolve();});});
 }else if(command==='figure-agent'){
  const config=readMachineConfig(required('config'));
  const settings=args.indexOf('--config');
  const agentArgs=args.filter((_,index)=>index!==settings&&index!==settings+1);
  if(!['prepare','complete','revision-brief','status','review'].includes(agentArgs[0]))throw Error('invalid figure-agent action');
  if(agentArgs[0]==='complete'&&!agentArgs.includes('--profile'))agentArgs.push('--profile',config.fontProfile);
  await run('workbench/run-public-pdf.mjs',[config.python,'agent',...agentArgs]);
 }else if(command==='prepare-figures'){
  requireWindows('Word 图源批量准备');
  const output=required('output');
  const parameters=[path.join(root,'scripts','prepare_figure_batch.py'),required('input'),output,'--check-runtime','1'];
  if(!args.includes('--preview-cache'))parameters.push('--preview-cache',path.join(output,'preview-cache'));
  for(const flag of ['preview-cache','review-thumbnails']){
   if(args.includes('--'+flag))parameters.push('--'+flag,required(flag));
  }
  const pairingPython=args.includes('--pairing-python')?required('pairing-python'):(process.env.JFW_PAIRING_PYTHON||localPython());
  const child=spawn(pairingPython,parameters,
   {stdio:'inherit',windowsHide:true,env:{...process.env,PYTHONUTF8:'1'}});
  await new Promise((resolve,reject)=>{child.once('error',reject);child.once('exit',code=>{process.exitCode=code??1;resolve();});});
 }else if(command==='adobe-preflight'){
  const child=spawn(localPython(),[path.join(root,'scripts','preflight_illustrator_pdf.py'),...args],{stdio:'inherit',windowsHide:true,env:{...process.env,PYTHONUTF8:'1'}});
  await new Promise((resolve,reject)=>{child.once('error',reject);child.once('exit',code=>{process.exitCode=code??1;resolve();});});
 }else if(command==='dense-vectors'||command==='dense-curves'){
  const child=spawn(localPython(),[path.join(root,'portable-production','preflight','journal_preflight','dense_curves.py'),...args],{stdio:'inherit',windowsHide:true,env:{...process.env,PYTHONUTF8:'1'}});
  await new Promise((resolve,reject)=>{child.once('error',reject);child.once('exit',code=>{process.exitCode=code??1;resolve();});});
 }else if(command==='inventory'){
  const {inspectFigureInventory,repeatedArticleFigures}=await import('./scripts/figure-inventory.mjs');
  const articles=JSON.parse(fs.readFileSync(required('expected'),'utf8').replace(/^\uFEFF/,''));
  const input=required('input');
  const report=inspectFigureInventory(input,articles);
  if(args.includes('--verify-pdf')&&report.complete){
   const pdf=report.items.filter(item=>/\.pdf$/i.test(item.relative));
   const result=spawnSync(localPython(),[path.join(root,'scripts','verify_figure_pages.py'),input],{
    input:JSON.stringify(pdf),encoding:'utf8',windowsHide:true,maxBuffer:16*1024*1024,
    env:{...process.env,PYTHONUTF8:'1'}
   });
   if(result.error||result.status!==0)throw Error(result.error?.message||result.stderr||'PDF verification failed');
   const findings=JSON.parse(result.stdout);
   const review=repeatedArticleFigures(report.items);
   const blockers=findings.filter(item=>item.issues.length);
   report.verification={pdfCount:pdf.length,findings,review};
   report.complete=blockers.length===0;
   if(!report.complete)report.items=[];
  }
  console.log(JSON.stringify(report,null,2));
  if(!report.complete)process.exitCode=1;
 }else if(command==='produce'&&args.includes('--input')){
  const python=process.platform==='linux'?mapLocalPath(localPython()):localPython();
  const parameters=['-m','headless','--input',required('input')];
  if(option('output'))parameters.push('--output',required('output'));
  if(option('job'))parameters.push('--job',required('job'));
  const child=spawn(python,parameters,{stdio:'inherit',windowsHide:true,cwd:path.join(root,'portable-production'),env:{...process.env,PYTHONPATH:path.join(root,'portable-production'),PYTHONUTF8:'1'}});
  await new Promise((resolve,reject)=>{child.once('error',reject);child.once('exit',code=>{process.exitCode=code??1;resolve();});});
 }else if(command==='doctor'&&!args.includes('--config')){
  const {loadJournalRules}=await import('./lib/journal-rules.mjs');
  const rules=loadJournalRules();
  console.log(JSON.stringify({status:'rules-ready',workbenchRequired:false,margin_pt:rules.normative.margin_pt,scale_floor_pt:rules.normative.scale_floor_pt,font_roles:rules.normative.font_roles,routes:['raster-only','screenshot-chart','vector-diagram']}));
 }else if(command==='configure'){
  console.log(JSON.stringify(configureLocal({python:required('python'),fontProfile:required('fonts'),workbenchRoot:required('data'),output:required('config'),refresh:args.includes('--refresh')})));
 }else{
  const configPath=required('config'),config=readMachineConfig(configPath);
  process.env.JFW_PYTHON=config.python;
  if(command==='package'){
   const request=JSON.parse(fs.readFileSync(required('request'),'utf8').replace(/^\uFEFF/,''));
   console.log(JSON.stringify(packageCurrentDelivery({...request,python:config.python})));
  }else if(command==='status'){
   const response=await fetch(new URL('/data',config.origin),{signal:AbortSignal.timeout(30000)});
   if(!response.ok)throw Error('workbench_http_'+response.status);
   const data=await response.json();console.log(JSON.stringify({articles:data.articles.length,figures:data.rows.length,statuses:data.rows.reduce((counts,row)=>{counts[row.status]=(counts[row.status]??0)+1;return counts;},{})}));
  }else{
   const runtime=await fixedProductionRuntime(config);
   if(command==='doctor'){
    const {loadJournalRules}=await import('./lib/journal-rules.mjs');
    const rules=loadJournalRules();
    const fontFile=config.fontProfile||config.fonts;
    console.log(JSON.stringify({status:'ready',engine:runtime,workbenchRoot:config.workbenchRoot,wordRoot:config.wordRoot,workbenchRequired:false,rules:{margin_pt:rules.normative.margin_pt,scale_floor_pt:rules.normative.scale_floor_pt,font_roles:rules.normative.font_roles},fontProfile:fontFile&&fs.existsSync(fontFile)? 'present':'missing',routes:['raster-only','screenshot-chart','vector-diagram','adobe-merge']}));
   }
   else if(command==='start'){process.env.JFW_MACHINE_CONFIG=configPath;await import('./workbench/server.mjs');}
   else if(command==='capacity')await run('workbench/run-public-pdf.mjs',[config.python,'capacity',required('spec'),'--profile',config.fontProfile,'--source-root',required('source-root'),...(config.cacheRoot?['--cache',config.cacheRoot]:[])]);
   else if(command==='produce'){
    const request=required('request');
    if(process.platform==='linux'){
     const {runProductionCli}=await import('./workbench/production-runner.mjs');
     await runProductionCli(config,readLocalJson(request));
    }else await run('workbench/production-runner.mjs',[configPath,request]);
   }
   else throw Error('unknown command: '+command);
  }
 }
}catch(error){console.error(error.message);process.exitCode=1;}
