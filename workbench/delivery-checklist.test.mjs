import test from 'node:test';
import assert from 'node:assert/strict';
import {deliveryChecklist,assertDeliveryChecklist,verifiedDeliveryState,approvedWidthDecision} from './delivery-checklist.mjs';
const hash='a'.repeat(64);
function fixture(){return {export_padding_audit:{rescaled:false,measurement_dpi:1200,target_padding_pt:.25,tolerance_pt:.065,pages:[{rescaled:false,protection_pt:.25,measured_margins_pt:[.25,.25,.25,.25]}]},pdf_sha256:hash,backend:'direct-pdf',status:'candidate-rendered',mechanical_checks_passed:true,engine_signature:'engine',
 font:{purpose:'production',fingerprint:hash,faces:{}},layout:{layout_evidence:{final_font_size_pt:8,initial_design_font_size_pt:8},texts:[]},source_bindings:[{path:'source.pdf',sha256:hash}],
 pdf_audit:{all_fonts_embedded:true,editable_text_font_styles_exact:true,neutral_rgb_300dpi:true,nonneutral_pixels:0,width_mm:79,height_mm:40,
 effective_path_strokes_05pt:true,audited_stroke_count:3,stroke_violations:[],text_multiset_exact:true,editable_text_pure_black:true,
 expected_text_characters:5,actual_text_characters:5,editable_text_margin_passed:true,minimum_text_margin_pt:.25}};}
const options={outputSha256:hash,widthMm:80,spec:{}};
test('public check receipt has scoped measurements and never claims delivery or acceptance',()=>{
 const report=fixture(),before=JSON.stringify(report),r=assertDeliveryChecklist(report,options);
 assert.equal(r.mechanicalStatus,'checked');assert.equal(r.stage,'offline-candidate');assert.equal(r.workbenchReturned,false);assert.equal(r.userAccepted,false);
 assert.match(r.checks.strokes.scope,/位图/);assert.ok(r.reviewPending.includes('InDesign-placement'));assert.equal(JSON.stringify(report),before);
});
test('missing, false, nonfinite and out of range evidence fails closed',()=>{
 for(const change of [r=>delete r.pdf_audit.effective_path_strokes_05pt,r=>r.pdf_audit.editable_text_font_styles_exact=false,r=>r.font.fingerprint='missing',r=>r.layout.layout_evidence.final_font_size_pt=5.9,r=>r.pdf_audit.width_mm=80.1,r=>r.pdf_audit.width_mm=NaN,r=>r.export_padding_audit.pages[0].measured_margins_pt[3]=0,r=>r.status='diagnostic-rendered']){
  const r=fixture();change(r);assert.throws(()=>assertDeliveryChecklist(r,options),/delivery_checklist_failed/);
 }
 assert.throws(()=>assertDeliveryChecklist(fixture(),{...options,widthMm:180}),/delivery_checklist_failed/);
 assert.throws(()=>deliveryChecklist(fixture(),{...options,outputSha256:'b'.repeat(64)}),/output_mismatch/);
});
test('pending stroke coverage is reported, not upgraded by overall checks flag',()=>{
 const r=fixture();r.overall_checks_passed=true;delete r.pdf_audit.effective_path_strokes_05pt;
 assert.equal(deliveryChecklist(r,options).checks.strokes.status,'pending');
});
test('workbench candidate and user acceptance are separate, hash-bound observations',()=>{
 const figure={id:'f',articleId:'a',reviewVersion:'v',status:'待终检',outputs:[{number:'1',file:{meta:{sha256:hash}}}]};
 const receipt={type:'production-delivery',id:'r',figureId:'f',articleId:'a',outputs:[{number:'1',sha256:hash}]};
 assert.equal(verifiedDeliveryState(figure,receipt).stage,'workbench-candidate');
 figure.status='终检通过';assert.equal(verifiedDeliveryState(figure,receipt).stage,'user-accepted');
 figure.outputs[0].file.meta.sha256='changed';assert.throws(()=>verifiedDeliveryState(figure,receipt),/binding/);
});
test('requested spec binds rule-file margin_pt (0.25pt) and rejects other padding values',()=>{
 {
  const r=fixture();
  assert.equal(assertDeliveryChecklist(r,{...options,spec:{policy:{export_crop_padding_pt:.25}}}).checks.margins.status,'checked');
  assert.equal(assertDeliveryChecklist(r,options).checks.margins.status,'checked');
 }
 for(const target of [0,.1,2,4,12]){
  const r=fixture();r.export_padding_audit.target_padding_pt=target;r.export_padding_audit.pages[0].protection_pt=target;r.export_padding_audit.pages[0].measured_margins_pt=[target,target,target,target];r.pdf_audit.minimum_text_margin_pt=target;
  const bound={...options,spec:{policy:{export_crop_padding_pt:target}}};
  assert.throws(()=>assertDeliveryChecklist(r,bound),/margins/);
  assert.throws(()=>assertDeliveryChecklist(r,options),/margins/);
 }
 for(const change of [r=>delete r.export_padding_audit,r=>r.export_padding_audit.pages[0].measured_margins_pt[3]=NaN,r=>r.export_padding_audit.pages[0].measured_margins_pt[3]=0]){const r=fixture();change(r);assert.throws(()=>assertDeliveryChecklist(r,options),/margins/);}
 assert.throws(()=>assertDeliveryChecklist(fixture(),{outputSha256:hash,widthMm:80}),/margins/);
});

test('invalid spec containers cannot authorize default padding',()=>{for(const spec of [null,false,0,'',[],{policy:null},{policy:[]}])assert.throws(()=>assertDeliveryChecklist(fixture(),{...options,spec}),/margins/);});

test('a real diagnostic spec is blocked even if the report claims candidate-rendered',()=>{assert.throws(()=>assertDeliveryChecklist(fixture(),{...options,spec:{policy:{diagnostic_only:true}}}),/margins/);});

test('physical checklist validates the same accepted tier as the production runner',()=>{
 const report=fixture(),spec={...options.spec,policy:{...options.spec?.policy,column:'auto',targetWidthMm:80,maxWidthMm:160}};
 const layout=report.layout.layout_evidence;
 layout.column_mm=160;
 layout.widthDecision={...spec.policy,acceptedTierMm:160,autoDouble:true,
  note:'已自动升双栏（80 → 160 mm）',reasons:['width-at-required-font']};
 report.pdf_audit.width_mm=115;
 assert.equal(approvedWidthDecision(spec,report).acceptedTierMm,160);
 assert.equal(deliveryChecklist(report,{...options,spec}).checks.dimensions.status,'checked');
 layout.widthDecision.reasons=[];
 assert.throws(()=>approvedWidthDecision(spec,report),/approved_width_decision_mismatch/);
 assert.equal(deliveryChecklist(report,{...options,spec}).checks.dimensions.status,'failed');
});
