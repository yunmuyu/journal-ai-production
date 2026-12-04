import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {adjudicateVisualReview,prepareVisualReview,visualChecks} from './visual-final-review.mjs';

test('visual decisions require three distinct observations bound to the current sheet',()=>{
 const packet={sheetSha256:'sheet',reference:{sha256:'source'},candidate:{sha256:'render'}};
 const checks=visualChecks.map(check=>({check,status:'PASS',observation:'Compared with source'}));
 const receipt={sheetSha256:'sheet',referenceSha256:'source',candidateSha256:'render',checks};
 assert.equal(adjudicateVisualReview(packet,receipt).status,'PASS');
 assert.equal(adjudicateVisualReview(packet,{...receipt,sheetSha256:'old'}).status,'REVIEW');
 assert.equal(adjudicateVisualReview(packet,{...receipt,checks:[checks[0],checks[0],checks[2]]}).status,'REVIEW');
 checks[1].status='REVIEW';
 assert.equal(adjudicateVisualReview(packet,receipt).status,'REVIEW');
 checks[2].status='FAIL';
 assert.equal(adjudicateVisualReview(packet,receipt).status,'FAIL');
});

test('failed physical gate stops before generating any sheet',async()=>{
 await assert.rejects(prepareVisualReview({physicalGate:{ok:false}}),/requires_passed_physical_gate/);
});

test('local PNG pair produces a hash-bound sheet and pending result',{skip:!process.env.JFW_PYTHON},async()=>{
 const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'visual-review-'));
 try{
  const png=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jI9sAAAAASUVORK5CYII=','base64');
  const source=path.join(tmp,'source.png'),candidate=path.join(tmp,'candidate.png');
  fs.writeFileSync(source,png);fs.writeFileSync(candidate,png);
  const sha256=createHash('sha256').update(png).digest('hex');
  const options={python:process.env.JFW_PYTHON,reference:{path:source,sha256},
   candidate:{path:candidate,sha256},output:path.join(tmp,'review'),physicalGate:{ok:true}};
  const result=await prepareVisualReview(options);
  assert.equal(result.status,'REVIEW');
  assert.equal(result.sheetSha256,createHash('sha256').update(fs.readFileSync(result.sheet)).digest('hex'));
  const receipt={sheetSha256:result.sheetSha256,referenceSha256:sha256,candidateSha256:sha256,
   checks:visualChecks.map(check=>({check,status:'PASS',observation:'Compared both panels'}))};
  const reviewed=await prepareVisualReview({...options,receipt});
  assert.equal(reviewed.status,'PASS');
  assert.equal((await prepareVisualReview({...options,receipt:{...receipt,candidateSha256:'stale'}})).status,'REVIEW');
  fs.appendFileSync(candidate,'changed');
  await assert.rejects(prepareVisualReview(options),/visual_review_input_changed/);
 }finally{fs.rmSync(tmp,{recursive:true,force:true});}
});
