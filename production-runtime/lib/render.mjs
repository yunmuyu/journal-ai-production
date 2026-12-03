import {auditNativeOutput} from './native-output-audit.mjs';
import {renderingPlanKey as visualPlan,reusableRender} from './render-reuse.mjs';
import {buildTrimGeometryReuse} from './trim-geometry-reuse.mjs';
import {COLOR_RULE_VERSION,resolveColorPolicy,colorPlanHash,assertColorAudit} from './color-policy.mjs';
import {auditDiagram} from './diagram-audit.mjs';
import {convertSvg} from './svg.mjs';
import {convertOffice} from './convert.mjs';
import{withAdobeSession}from'./desktop-notice.mjs';
import { mkdirSync,existsSync,copyFileSync,readFileSync } from 'node:fs';

import path from 'node:path';

import { execFileSync } from 'node:child_process';

import { adobe,packageRoot } from './adobe.mjs';

import { readJson,writeJson,fileHash,sha256,validatePlan,exportPadding,resolveInside,logEvent } from './core.mjs';

import { updateFigure } from './jobs.mjs';
import { pythonRuntime } from './ingest.mjs';

export function assertMetafileRoute(source,route){
 if(/\.(?:emf|wmf)$/i.test(source)&&route!=='vector-reletter')
  throw Error('METAFILE_VECTOR_FIRST: Word 的 EMF/WMF 图源须先转换成矢量 PDF，核对线路和标注，再走 vector-reletter 换字；请勿先栅格化或按截图重画。');
}

export function render(root,planFile,options={}){return withAdobeSession(['Illustrator','Photoshop'],()=>renderInternal(root,planFile,options));}
function renderInternal(root,planFile,options={}){

 root=path.resolve(root);const rawPlan=readJson(planFile),p=validatePlan(options.fitSource&&options.reuseOnly?{...rawPlan,columnConstraint:undefined}:rawPlan),state=readJson(path.join(root,'job.json')),figure=state.figures.find(f=>f.id===p.figureId);if(!figure)throw Error('Plan figure not in job');

 const source=resolveInside(root,figure.source);if(fileHash(source)!==p.sourceHash||figure.sourceHash!==p.sourceHash)throw Error('Plan source revision mismatch');

 assertMetafileRoute(source,p.route);
 const colorPolicy=resolveColorPolicy(p,p.sourceHash);p.colorPolicy=colorPolicy.mode;p.grayscale=colorPolicy.mode==='grayscale';p.colorRuleVersion=COLOR_RULE_VERSION;
 const effectiveCrop=p.crop||figure.crop||[0,0,0,0];p.crop=effectiveCrop;validatePlan(p);

 const generator=path.join(process.env.JFW_FLOWCHART_ROOT||path.join(packageRoot,'flowchart'),'assets/AI流程图生成器.jsx');

 const driverFiles=['illustrator.jsx','label-placement.jsx','label-placement-native.jsx','photoshop.jsx','common.jsx','invoke.js','editorial-generator.jsx','editorial-layout.jsx','vector-labels.jsx','editorial-parallel.jsx','editorial-bars.jsx'].map(f=>path.join(packageRoot,'adobe',f));driverFiles.push(path.join(packageRoot,'lib/trim-geometry-reuse.mjs'),path.join(packageRoot,'lib/svg.mjs'),path.join(packageRoot,'scripts/svg_page.py'),path.join(packageRoot,'lib/render.mjs'),path.join(packageRoot,'lib/render-reuse.mjs'),path.join(packageRoot,'lib/native-output-audit.mjs'),path.join(packageRoot,'lib/diagram-audit.mjs'),path.join(packageRoot,'lib/path-containment.mjs'),path.join(packageRoot,'scripts/audit_pdf.py'),path.join(packageRoot,'scripts/ink_bounds.py'));if(p.route==='rebuild')driverFiles.push(generator);
 if(p.graph?.kind==='technical'){driverFiles.push(path.join(path.dirname(generator),'technical-layouts.jsx'),path.join(path.dirname(generator),'../scripts/technical-schema.cjs'));for(const panel of p.graph.panels||[]){if(!existsSync(panel.image.path)||fileHash(panel.image.path)!==panel.image.sha256)throw Error('Technical image source changed');driverFiles.push(panel.image.path);}}

 driverFiles.push(path.join(packageRoot,'lib/adobe.mjs'),path.join(packageRoot,'lib/data-audit.mjs'),path.join(packageRoot,'lib/core.mjs'),path.join(packageRoot,'lib/label-layout-contract.mjs'),path.join(packageRoot,'lib/color-policy.mjs'),path.join(packageRoot,'scripts/normalize_svg_color.py'),path.join(packageRoot,'scripts/audit_color.py'));
 const toolHashes=driverFiles.map(file=>({file,sha256:fileHash(file)})),planHash=colorPlanHash(p,toolHashes,colorPolicy);

 const rel='renders/'+figure.id+'/'+planHash.slice(0,16),directory=path.join(root,rel);mkdirSync(directory,{recursive:true});

 const reused=reusableRender(root,figure,p,toolHashes,{forFit:options.fitSource===true&&options.reuseOnly===true});if(reused)return reused;
 const cache=path.join(directory,'render.json');if(existsSync(cache)){const old=readJson(cache);if(old.ok&&existsSync(old.output)&&fileHash(old.output)===old.outputHash&&existsSync(old.ai)&&fileHash(old.ai)===old.aiHash&&existsSync(old.preview)&&fileHash(old.preview)===old.previewHash){try{assertColorAudit(old);return {cached:true,...old};}catch(invalidColorCache){}}}

 if(options.reuseOnly)return null;
 writeJson(path.join(directory,'plan.json'),p);updateFigure(root,figure.id,{status:'rendering',planHash});const start=Date.now();

 try{

  let scaleSource=null;
  if(p.uniformScaleFrom){
   const request=p.uniformScaleFrom;scaleSource=readJson(request.recordFile);assertColorAudit(scaleSource);
   if(scaleSource.sourceHash!==p.sourceHash||scaleSource.figureId!==p.figureId||scaleSource.ai!==request.ai||scaleSource.aiHash!==request.aiHash||!Number.isFinite(request.factor)||request.factor<=0||request.factor>1)throw Error('Uniform scale source binding mismatch');
   const originalPlan=readJson(scaleSource.planFile),expected={...p,fontSize:originalPlan.fontSize};delete expected.uniformScaleFrom;expected.widthMm=originalPlan.widthMm;if(originalPlan.columnConstraint===undefined)delete expected.columnConstraint;else expected.columnConstraint=originalPlan.columnConstraint;if(expected.graph)expected.graph={...expected.graph,fontSize:originalPlan.graph.fontSize,widthClass:originalPlan.graph.widthClass};
   const baseBounds=scaleSource.adobe.snapshot.artboard;
   const naturalWidthMm=(baseBounds[2]-baseBounds[0])*25.4/72;
   const factor=p.widthMm/naturalWidthMm;
   if(originalPlan.fontSize!==8 || scaleSource.uniformScale || !(factor>0 && factor<1) ||
      Math.abs(request.factor-factor)>1e-8 || Math.abs(p.fontSize-8*factor)>1e-8)
    throw Error('FONT_SCALE_EVIDENCE_REQUIRED: 请先生成 8 pt 原尺寸版，再用 fit 按栏宽 ÷ 实测宽度等比缩放；字号必须等于 8 pt × 同一比例。');
   if(visualPlan(expected)!==visualPlan(originalPlan))throw Error('Uniform scale requires unchanged base artwork plan');
   if(Math.min(...(scaleSource.adobe.snapshot.texts||[]).map(t=>t.size),originalPlan.fontSize)*request.factor<6-1e-8)throw Error('LAYOUT_REFLOW_REQUIRED: uniform scale below 6pt');
  }
  const input=path.join(directory,'input'+(scaleSource?'.ai':path.extname(source)));copyFileSync(scaleSource?scaleSource.ai:source,input);

  let reqInput=input,heightMm,psResult=null,colorNormalization={ok:true,kind:'generated-editorial-gray',geometryPreserved:null};
  const vectorInput=!scaleSource&&/\.(?:emf|wmf)$/i.test(input)?convertOffice(root,source).outputs.find(output=>output.kind==='metafile')?.path:input;
  if(!vectorInput)throw Error('METAFILE_VECTOR_MISSING: 未取得原图的单图矢量 PDF，请检查 Office 转换结果。');
  const inputExt=path.extname(vectorInput).toLowerCase(),normalizer=path.join(packageRoot,'scripts/normalize_svg_color.py');
  if(!scaleSource&&!['rebuild','chart-redraw'].includes(p.route)){
   const kind=inputExt==='.svg'?'svg':p.route==='vector-reletter'?'pdf':'image',extension=kind==='svg'?'.svg':kind==='pdf'?'.pdf':'.png';
   reqInput=path.join(directory,'normalized-color'+extension);
   colorNormalization=JSON.parse(execFileSync(pythonRuntime(),[normalizer,vectorInput,reqInput,'--policy',colorPolicy.mode,'--kind',kind],{encoding:'utf8',windowsHide:true,timeout:60000,env:{...process.env,PYTHONIOENCODING:'utf-8'}}));
  }
  if(vectorInput!==input){
   execFileSync(pythonRuntime(),['-c','import sys, fitz; d=fitz.open(sys.argv[1]); assert len(d)==1 and d[0].get_drawings(), "METAFILE_VECTOR_MISSING: conversion has no vector paths; extract the EMF from Word and retry vector export."',reqInput],{windowsHide:true,timeout:30000});
  }
  writeJson(path.join(directory,'color-normalization.json'),colorNormalization);
  if(!scaleSource&&p.nativeSvg&&path.extname(input).toLowerCase()!=='.svg')throw Error('nativeSvg requires an SVG source');
  if(!scaleSource&&p.route==='vector-reletter'&&path.extname(input).toLowerCase()==='.svg'&&!p.nativeSvg)reqInput=convertSvg(root,reqInput).outputs[0].path;
  if(!scaleSource&&p.route!=='rebuild'&&p.route!=='vector-reletter'&&p.route!=='chart-redraw'){

   const normalizedInput=reqInput;reqInput=path.join(directory,'prepared.png');psResult=adobe('photoshop',{input:normalizedInput,output:reqInput,format:'png',grayscale:false,rgbForIllustrator:true},path.join(directory,'prepare'));

   const c=p.crop||figure.crop||[0,0,0,0];p.crop=c;heightMm=p.widthMm*(psResult.heightPx*(1-c[1]-c[3]))/(psResult.widthPx*(1-c[0]-c[2]));

  }else heightMm=p.heightMm||100;

  if(!scaleSource&&p.route==='rebuild'){

   const skill=process.env.JFW_FLOWCHART_ROOT||path.join(packageRoot,'flowchart');const graph=path.join(directory,'graph.json');writeJson(graph,p.graph);

   execFileSync(process.execPath,[path.join(skill,'scripts/validate_flowchart.js'),graph],{encoding:'utf8',windowsHide:true});

  }

  const drawPlan=JSON.parse(JSON.stringify(p));
  if(p.graph?.kind==='technical'&&p.graph.panels){for(let index=0;index<p.graph.panels.length;index++){const image=p.graph.panels[index].image,out=path.join(directory,'technical-image-'+index+'.png');execFileSync(pythonRuntime(),[normalizer,image.path,out,'--policy',colorPolicy.mode,'--kind','image'],{encoding:'utf8',windowsHide:true,timeout:60000,env:{...process.env,PYTHONIOENCODING:'utf-8'}});drawPlan.graph.panels[index].image.path=out;}}
  const ai=path.join(directory,'figure.ai'),pdf=path.join(directory,'figure.pdf'),preview=path.join(directory,'preview.png');

  let result=adobe('illustrator',{mode:scaleSource?'uniform-scale':'render',scaleFactor:p.uniformScaleFrom?.factor,input:reqInput,plan:drawPlan,heightMm,ai,pdf,preview,generator:path.join(process.env.JFW_FLOWCHART_ROOT||path.join(packageRoot,'flowchart'),'assets/AI流程图生成器.jsx')},path.join(directory,'draw'));

  if(scaleSource?.adobe.labelPlacement?.ok===true&&result.pathGeometryPreserved===true){
   result.labelPlacement={ok:true,placements:scaleSource.adobe.labelPlacement.placements.map(({id,placement,ownerName,ownerPathIndex})=>({id,placement,ownerName,ownerPathIndex})),frameEdits:[],proof:{kind:'uniform_scaled_verified_placement',sourceRecord:scaleSource.recordFile||p.uniformScaleFrom.recordFile,sourceAiHash:scaleSource.aiHash,factor:p.uniformScaleFrom.factor}};
   result.protectedGeometryPreserved=true;
  }
  const drawSavedAiHash=fileHash(ai),drawEvidenceHash=fileHash(path.join(directory,'draw','result.json'));
  if(!scaleSource&&['raster-reletter','compose','vector-reletter','chart-redraw'].includes(p.route)&&p.tightExport!==false&&!result.nativeTightExport){
   const measured=JSON.parse(execFileSync(pythonRuntime(),[path.join(packageRoot,'scripts/ink_bounds.py'),preview],{encoding:'utf8',windowsHide:true,timeout:30000}));
   const [l,t,r,b]=result.snapshot.artboard,[x0,y0,x1,y1]=measured.pixels,[pw,ph]=measured.size,dx=(r-l)/pw,dy=(t-b)/ph,pad=exportPadding(p.exportPaddingPt);
   const bounds=[l+x0*dx-pad[0],t-y0*dy+pad[1],l+x1*dx+pad[2],t-y1*dy-pad[3]];
   for(const text of result.snapshot.texts||[]){if(!text.inkBounds)continue;const ink=Array.isArray(text.inkBounds)?text.inkBounds:text.inkBounds.split(/\s+/).map(Number);bounds[0]=Math.min(bounds[0],ink[0]-pad[0]);bounds[1]=Math.max(bounds[1],ink[1]+pad[1]);bounds[2]=Math.max(bounds[2],ink[2]+pad[2]);bounds[3]=Math.min(bounds[3],ink[3]-pad[3]);}
   const previousIssues=result.mechanicalIssues||[],preservedGeometry=result.pathGeometryPreserved,preservedFit=result.layoutFit,labelPlacement=result.labelPlacement,protectedGeometry=result.protectedGeometryPreserved;const geometryReuse=p.route==='vector-reletter'&&p.trimGeometryReuseExperiment!==false&&result.pathGeometryPreserved===true&&!(result.mechanicalIssues||[]).length&&!labelPlacement?.frameEdits?.length?buildTrimGeometryReuse({plan:{...p,trimGeometryReuseExperiment:true},result,ai,drawResultFile:path.join(directory,'draw','result.json'),expectedSavedAiHash:drawSavedAiHash,expectedDrawResultHash:drawEvidenceHash,expectedToolHashes:toolHashes}):null;result=adobe('illustrator',{mode:'trim',input:ai,bounds,ai,pdf,preview,...(geometryReuse?{geometryReuse,preflightInputHash:geometryReuse.savedAiHash}:{})},path.join(directory,'trim'));result.mechanicalIssues=previousIssues.concat(result.mechanicalIssues||[]);result.pathGeometryPreserved=preservedGeometry;result.labelPlacement=labelPlacement;result.protectedGeometryPreserved=protectedGeometry;result.layoutFit=preservedFit;result.exportTrim={before:[l,t,r,b],after:bounds,paddingPt:p.exportPaddingPt===undefined?0.25:p.exportPaddingPt};
  }
  if(p.route==='vector-reletter'||p.diagramKind||p.route==='rebuild'&&['flowchart','blockDiagram','signalFlow'].includes(p.graph?.kind||'flowchart')){
   const owners=[];
   for(const placed of result.labelPlacement?.placements||[]){const text=(result.snapshot.texts||[]).find(t=>t.name==='JFW_LAYOUT_TEXT_'+placed.id),pathIndex=(result.snapshot.pathGeometry||[]).findIndex(p=>p.name===placed.ownerName);if(text&&pathIndex>=0)owners.push({textIndex:text.index,pathIndex,placement:placed.placement,verifiedBeforeExport:result.labelPlacement.ok===true&&result.protectedGeometryPreserved===true});}
   result.diagramAudit=auditDiagram(result.snapshot,{owners,checkPathContainment:p.checkPathContainment===true,expectedNodeIds:(p.graph?.nodes||[]).filter(n=>n.text&&['process','terminator','ellipse','decision'].includes(n.shape)).map(n=>n.id)});
   result.mechanicalIssues=(result.mechanicalIssues||[]).concat(result.diagramAudit.issues);
   result.layoutCoverage={...result.diagramAudit.coverage,status:result.diagramAudit.issues.length?'issues':result.diagramAudit.coverage.ownerPadding==='checked'?'checked':'incomplete'};
  }else result.layoutCoverage={status:'incomplete',reason:'Raster contents and undeclared layout semantics require visual review'};
  result.outputAudit=auditNativeOutput(result.snapshot,p);
  result.mechanicalIssues=(result.mechanicalIssues||[]).concat(result.outputAudit.issues);
  writeJson(path.join(directory,'mechanical-audit.json'),{issues:result.mechanicalIssues,layoutCoverage:result.layoutCoverage,output:result.outputAudit});
  if(result.mechanicalIssues.length)throw Error('MECHANICAL_CHECK_FAILED: '+JSON.stringify(result.mechanicalIssues));
  const pdfPreview=path.join(directory,'pdf-preview.png');let pdfAudit;try{pdfAudit=JSON.parse(execFileSync(pythonRuntime(),[path.join(packageRoot,'scripts/audit_pdf.py'),pdf,preview,pdfPreview,p.route,String(scaleSource?0.5*p.uniformScaleFrom.factor:0.5)],{encoding:'utf8',windowsHide:true,timeout:60000,env:{...process.env,PYTHONIOENCODING:'utf-8'}}));}catch(error){throw Error('PDF visual audit failed: '+String(error.stdout||error.message));}
  let output=pdf;

  if(p.route==='image'){

   output=path.join(directory,'figure.jpg');

   psResult=adobe('photoshop',{input:preview,output,format:'jpg',...(p.action?{action:p.action}:{widthMm:p.widthMm}),grayscale:false},path.join(directory,'export-jpg'));

   if(psResult.heightPx<10||Math.abs(psResult.widthMm-p.widthMm)>0.15||Math.abs(psResult.heightMm/psResult.widthMm-heightMm/p.widthMm)>0.02)throw Error('JPG dimensions or crop aspect do not match plan');

  }

  for(const file of [ai,output,preview])if(!existsSync(file))throw Error('Expected output missing: '+file);

  const planRecordFile=path.join(directory,'plan.json');
  const record={ok:true,recordFile:cache,uniformScale:scaleSource?{factor:p.uniformScaleFrom.factor,sourceRecord:p.uniformScaleFrom.recordFile,sourceAiHash:scaleSource.aiHash}:null,figureId:figure.id,source,sourceHash:figure.sourceHash,planFile:planRecordFile,planFileHash:fileHash(planRecordFile),planHash,toolHashes,colorPolicy,colorNormalization,colorNormalizationFile:path.join(directory,'color-normalization.json'),colorNormalizationHash:fileHash(path.join(directory,'color-normalization.json')),pdf,pdfHash:fileHash(pdf),output,outputHash:fileHash(output),ai,aiHash:fileHash(ai),preview,previewHash:fileHash(preview),durationMs:Date.now()-start,adobe:result,photoshop:psResult,pdfAudit,pdfPreview};
  const bindings={sourceHash:record.sourceHash,planHash,planFileHash:record.planFileHash,pdfHash:record.pdfHash,outputHash:record.outputHash,aiHash:record.aiHash,previewHash:record.previewHash,toolFingerprint:sha256(toolHashes.map(x=>x.sha256).join(''))},colorRequest=path.join(directory,'color-audit-request.json'),colorReport=path.join(directory,'color-audit.json');
  writeJson(colorRequest,{ruleVersion:COLOR_RULE_VERSION,policy:colorPolicy.mode,approval:colorPolicy.approval,bindings,route:p.route,source,planFile:planRecordFile,pdf,output,ai,preview,report:colorReport});
  try{execFileSync(pythonRuntime(),[path.join(packageRoot,'scripts/audit_color.py'),colorRequest],{encoding:'utf8',windowsHide:true,timeout:60000,env:{...process.env,PYTHONIOENCODING:'utf-8'}});}catch(error){throw Error('Final color audit failed: '+String(error.stdout||error.message));}
  record.colorAudit={...readJson(colorReport),auditFile:colorReport,auditHash:fileHash(colorReport)};assertColorAudit(record);

  writeJson(cache,record);updateFigure(root,figure.id,{status:'needs_review',render:rel+'/render.json',planHash});logEvent(root,{event:'rendered',id:figure.id,planHash,durationMs:record.durationMs});return record;

 }catch(error){updateFigure(root,figure.id,{status:'failed',error:error.message,planHash});logEvent(root,{event:'render_failed',id:figure.id,error:error.message});throw error;}

}

export function inspect(root,id){const state=readJson(path.join(root,'job.json')),f=state.figures.find(x=>x.id===id);if(!f)throw Error('Unknown figure');const source=resolveInside(root,f.source),dir=path.resolve(root,'inspect',id);mkdirSync(dir,{recursive:true});const input=path.join(dir,'input'+path.extname(source));copyFileSync(source,input);const prepared=path.extname(input).toLowerCase()==='.svg'?convertSvg(root,input).outputs[0].path:input;return adobe('illustrator',{mode:'inspect',input:prepared},dir);}
