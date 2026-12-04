import fs from 'node:fs';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {fileURLToPath} from 'node:url';
import {atomicJson} from './revision-jobs.mjs';

const exec=promisify(execFile);
const sha=file=>createHash('sha256').update(fs.readFileSync(file)).digest('hex');
const script=fileURLToPath(new URL('../scripts/figure_visual_sheet.py',import.meta.url));
export const visualChecks=['text-completeness','mask-legend-annotation','overall-layout'];

export function adjudicateVisualReview(packet,receipt){
 if(!receipt)return {status:'REVIEW',reason:'awaiting-visual-assessment'};
 if(receipt.sheetSha256!==packet.sheetSha256||
    receipt.referenceSha256!==packet.reference.sha256||receipt.candidateSha256!==packet.candidate.sha256||
    !Array.isArray(receipt.checks)||receipt.checks.length!==visualChecks.length||
    new Set(receipt.checks.map(item=>item?.check)).size!==visualChecks.length||
    receipt.checks.some(item=>!visualChecks.includes(item?.check)||!['PASS','FAIL','REVIEW'].includes(item.status)||
      typeof item.observation!=='string'||!item.observation.trim())){
  return {status:'REVIEW',reason:'invalid-or-stale-visual-assessment'};
 }
 const status=receipt.checks.some(item=>item.status==='FAIL')?'FAIL':
  receipt.checks.every(item=>item.status==='PASS')?'PASS':'REVIEW';
 return {status,checks:receipt.checks,assessmentSha256:packet.sheetSha256};
}

export async function prepareVisualReview({python,reference,candidate,output,physicalGate,receipt,timeout=10000}){
 if(physicalGate?.ok!==true)throw Error('visual_review_requires_passed_physical_gate');
 if(sha(reference.path)!==reference.sha256||sha(candidate.path)!==candidate.sha256)
  throw Error('visual_review_input_changed');
 if(path.extname(candidate.path).toLowerCase()!=='.png')throw Error('visual_review_candidate_png_required');
 if(reference.page!==undefined&&(!Number.isSafeInteger(reference.page)||reference.page<0))
  throw Error('visual_review_invalid_reference_page');
 fs.mkdirSync(output,{recursive:true});
 const sheet=path.join(output,'comparison.png');
 await exec(python,['-X','utf8',script,reference.path,candidate.path,sheet,String(reference.page??-1)],{windowsHide:true,timeout});
 if(sha(reference.path)!==reference.sha256||sha(candidate.path)!==candidate.sha256)
  throw Error('visual_review_input_changed');
 const packet={version:1,reference,candidate,sheet,sheetSha256:sha(sheet),physicalGatePassed:true};
 const result={...packet,...adjudicateVisualReview(packet,receipt)};
 atomicJson(path.join(output,'visual-review.json'),result);
 return result;
}
