// Explicit public engine entry; never inherit an installed Skill's Python module path.
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import path from 'node:path';
import {existsSync,realpathSync,readFileSync} from 'node:fs';

function resolvedTarget(value){
 if(existsSync(value))return realpathSync(value);
 const parent=path.dirname(value);
 return parent===value?value:path.join(resolvedTarget(parent),path.basename(value));
}
function contains(root,child){
 const relative=path.relative(root,child);
 return relative===''||(!path.isAbsolute(relative)&&relative!=='..'&&!relative.startsWith('..'+path.sep));
}
function preflight(args){
 if(!['render','capacity'].includes(args[0])||args.includes('--help')||args.includes('-h'))return;
 const value=flag=>{const i=args.indexOf(flag);return i<0?undefined:args[i+1];};
 for(const [label,file] of [['规格',args[1]],['字体配置',value('--profile')],['素材目录',value('--source-root')]]){
  if(!file||file.startsWith('--')||!existsSync(path.resolve(file)))throw Error('PDF_INPUT_MISSING: '+label+'不存在，请核对参数和绝对路径。');
 }
 const output=value('--output');
 if(args[0]==='render'){
  if(!output||output.startsWith('--'))throw Error('PDF_OUTPUT_REQUIRED: 请用 --output 指定与素材目录并列的输出目录。');
  const source=resolvedTarget(path.resolve(value('--source-root'))),target=resolvedTarget(path.resolve(output));
  if(contains(source,target)||contains(target,source))throw Error('output_source_overlap: 请把 --output 放到 --source-root 的同级目录，不能嵌套。');
 }
 const spec=JSON.parse(readFileSync(args[1],'utf8').replace(/^\uFEFF/,''));
 if(spec.sources?.some(source=>/\.vsdx?$/i.test(source.path??''))&&['tree','graph','scene'].includes(spec.kind)&&!spec.source_structure_contract)
  throw Error('VISIO_STRUCTURE_CONTRACT_REQUIRED: 先按原图登记节点、连接端口和箭头方向并绑定原件，再运行容量检查或出图。');
}
const [python,...args]=process.argv.slice(2);
if(!python||!args.length){console.error('Usage: node workbench/run-public-pdf.mjs <configured-python> <journal_pdf arguments...>');process.exitCode=2;}
else try{
 preflight(args);
 if(args[0]==='check-single-fit'){
  if(args.length!==2||!existsSync(args[1]))throw Error('Usage: check-single-fit <已裁边且完成结构核验的单页PDF>');
  const script=[
   'import json,sys,pymupdf',
   'with pymupdf.open(sys.argv[1]) as pdf:',
   '    if len(pdf)!=1: raise ValueError("需要独立的单图 PDF")',
   '    page=pdf[0]',
   '    sizes=[s["size"] for b in page.get_text("dict",flags=pymupdf.TEXTFLAGS_TEXT)["blocks"] for l in b.get("lines",[]) for s in l["spans"] if s["text"].strip()]',
   '    if not sizes: raise ValueError("未找到可测量的正文，无法代替单栏判定")',
   '    mm=page.rect.width*25.4/72',
   '    scale=min(1,80/mm)',
   '    pt=min(sizes)*scale',
   '    print(json.dumps(dict(actual_width_mm=mm,scale=scale,minimum_after_scale_pt=pt,single_column_feasible=pt>=6)))',
  ].join('\n');
  const result=spawnSync(python,['-c',script,path.resolve(args[1])],{stdio:'inherit',windowsHide:true,env:{...process.env,PYTHONUTF8:'1'}});
  if(result.error)throw result.error;
  process.exitCode=result.status??1;
 }else{
 if(['render','capacity'].includes(args[0])){
  if(args[1])args[1]=path.resolve(args[1]);
  for(let i=2;i<args.length-1;i++)if(['--source-root','--profile','--output'].includes(args[i]))args[++i]=path.resolve(args[i]);
 }
 if(args[0]==='agent'){
  const pathFlags=new Set(['--job','--reply','--patch','--selection','--profile','--cache','--record','--production-policy-exceptions']);
  for(let i=2;i<args.length;i++){
   if(pathFlags.has(args[i])&&args[i+1]&&!args[i+1].startsWith('-'))args[++i]=path.resolve(args[i]);
   else if(args[i]==='--workers'&&args[i+1])i++;
   else if(args[1]==='prepare'&&!args[i].startsWith('-'))args[i]=path.resolve(args[i]);
  }
 }
 const engine=fileURLToPath(new URL('../portable-production/direct-pdf/',import.meta.url));
 const bootstrap='import pathlib,runpy,sys; import journal_pdf; expected=pathlib.Path(sys.argv.pop(1)).resolve(); actual=pathlib.Path(journal_pdf.__file__).resolve(); assert actual.parent==expected/"journal_pdf", "Wrong journal_pdf runtime: "+str(actual); print("journal_pdf_module="+str(actual),file=sys.stderr); sys.argv[0]="journal_pdf"; runpy.run_module("journal_pdf",run_name="__main__")';
 const result=spawnSync(python,['-c',bootstrap,engine,...args],{cwd:engine,env:{...process.env,PYTHONPATH:engine,PYTHONUTF8:'1',PYTHONIOENCODING:'utf-8'},stdio:'inherit',windowsHide:true});
 if(result.error){console.error(result.error.message);process.exitCode=1;}else process.exitCode=result.status??1;
 }
}catch(error){console.error(error.message);process.exitCode=2;}
