"""Read-only aggregate evaluation artifact. No reference texts or identifiers."""
import json
import os
from pathlib import Path

PUBLIC_KEYS={'format','reference_records','frames','field_agreement','frame_field_agreement','overall_agreement','case_agreement','confusion_matrix','per_class_counts','evidence_grounding','trustpilot_price_signal_diagnostic','discrepancy_count','cases_with_discrepancies','discrepancy_summary','provider_comparability','improvements','limitations','research_details'}
FORBIDDEN_KEYS={'golden_id','evidence_id','text_as_supplied','evidence_excerpt','human_evidence_excerpt','notes','reviewer','annotator','source_locator','source_url','workbook_path','provider_record_review','classification_discrepancies'}


def validate(data):
    if set(data)!=PUBLIC_KEYS or data.get('format')!='uc-reference-evaluation-v1' or data.get('reference_records')!=30:
        raise ValueError('invalid_evaluation_aggregate_schema')
    def walk(value):
        if isinstance(value,dict):
            if FORBIDDEN_KEYS & set(value):raise ValueError('private_evaluation_fields_forbidden')
            for child in value.values():walk(child)
        elif isinstance(value,list):
            for child in value:walk(child)
    walk(data)
    # Fail closed on unexpected nested fields; never let an otherwise valid
    # top-level projection smuggle row identities or annotations into publication.
    list_schemas={
        'field_agreement':{'field','compared','agreed','agreement'},
        'frame_field_agreement':{'frame','field','compared','agreed','agreement'},
        'case_agreement':{'frame','compared','all_comparable_fields_agreed','agreement'},
        'confusion_matrix':{'frame','field','reference','original','count'},
        'per_class_counts':{'field','class','reference_count','original_count','agreed'},
        'discrepancy_summary':{'frame','field','reference','original','count'},
        'improvements':{'area','action','basis'}}
    for key,fields in list_schemas.items():
        if not isinstance(data[key],list) or any(set(row)!=fields for row in data[key]):
            raise ValueError('invalid_evaluation_nested_schema')
    schemas={
        'frames':{'app_pricing','trustpilot'},
        'overall_agreement':{'compared','agreed','agreement','definition'},
        'evidence_grounding':{'references','exact_matches','supported_matches','exact_match_rate','definition','by_frame'},
        'trustpilot_price_signal_diagnostic':{'compared','concordant','concordance','confusion_matrix','definition'},
        'provider_comparability':{'status','records','pairs'},
        'research_details':{'reference_method','annotation_methods','review_statuses','reviewer_present_records','independent_human_validation','reference_freeze_sha256','reference_frozen_at','comparison_started_at','identity_reconciled_records','codebook_values_validated_records','historical_blinding_verified','model_requests','category_crosswalk','numerical_method'}}
    for key,fields in schemas.items():
        if set(data[key])!=fields:raise ValueError('invalid_evaluation_nested_schema')
    for rows,fields in [(data['evidence_grounding']['by_frame'],{'frame','references','exact_matches'}),
                        (data['trustpilot_price_signal_diagnostic']['confusion_matrix'],{'reference','original','count'}),
                        (data['provider_comparability']['pairs'],{'frame','reference','original','count'})]:
        if any(set(row)!=fields for row in rows):raise ValueError('invalid_evaluation_nested_schema')
    details=data['research_details']
    if details['independent_human_validation'] is not False or details['historical_blinding_verified'] is not False or details['model_requests']!=0:
        raise ValueError('unsupported_reference_validation_claim')
    if details['reference_frozen_at']>details['comparison_started_at']:
        raise ValueError('reference_not_frozen_before_comparison')
    overall=data['overall_agreement']
    if overall['compared']!=sum(r['compared'] for r in data['field_agreement']) or overall['agreed']!=sum(r['agreed'] for r in data['field_agreement']):
        raise ValueError('inconsistent_evaluation_totals')
    for item in data['field_agreement']+[overall]:
        if not 0<=item['agreed']<=item['compared'] or abs(item['agreement']-item['agreed']/item['compared'])>1e-12:
            raise ValueError('inconsistent_evaluation_rate')
    if sum(r['count'] for r in data['confusion_matrix'])!=overall['compared'] or sum(r['count'] for r in data['discrepancy_summary'])!=overall['compared']-overall['agreed']:
        raise ValueError('inconsistent_evaluation_matrix')
    return data


def load(path=None):
    root=Path(__file__).resolve().parents[1]
    default=root/'resources/classification_evaluation.json'
    if not default.exists() and os.environ.get('UC_PUBLIC_MODE')!='1':
        default=root/'dist/github/uc-intelligence/resources/classification_evaluation.json'
    path=Path(path or os.environ.get('UC_CLASSIFICATION_EVALUATION',default))
    return validate(json.loads(path.read_text()))
