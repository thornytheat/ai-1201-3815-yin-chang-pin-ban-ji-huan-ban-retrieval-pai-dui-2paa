from .contracts import Selection, eligible, list_rejections


def selected_item(finding, *, citation=False):
    value = finding.candidate
    row = value.row
    output = {'id': value.identity, 'label': row['label'], 'channels': list(value.channels),
              'value': finding.operational, 'source': finding.source, 'evidence': finding.facts or {},
              'matched_terms': sorted(value.terms)}
    if citation:
        output['quote'] = row.get('text', '')
        output['span'] = row.get('attributes', {}).get('span')
    return output


def choose(findings, request, metadata, runtime):
    rejections = list_rejections(findings)
    approved = eligible(findings)
    ordered, measures = rank(approved, request, metadata, runtime)
    unique = []
    keys = set()
    for item in ordered:
        if item.candidate.identity in keys:
            continue
        keys.add(item.candidate.identity)
        unique.append(item)
        if len(unique) == request.limit:
            break
    evidence = dict(measures, eligible_count=len(approved), unique_selected=len(unique))
    return Selection(tuple(unique), rejections, evidence)


def decision_envelope(selection, request, view, retrieval):
    listed = [selected_item(finding, citation=False) for finding in selection.ordered]
    result = {
        'action': 'dispatch-print-forme' if listed else 'hold-for-plate-inspection',
        'pressroom': request.scope,
        'as_of': request.at.isoformat(),
        'generation': view.generation,
        'cursor': view.cursor,
        'safety_epoch': view.safety_epoch,
        'snapshot': view.digest,
        'forme_dispatch_queue': listed,
        'reasons': selection.reasons,
        'selection': selection.evidence,
        'retrieval': retrieval,
    }
    return result


def rank(presses, request, metadata, runtime):
    def dispatch_priority(machine):
        slack = machine.facts['remaining_gripper_width']
        return machine.operational + slack / 120, -machine.candidate.strength, machine.candidate.identity
    options = sorted(presses, key=dispatch_priority)
    return options, {'queue_covered': sum(item.source != 'stable-appointment' for item in options),
                     'verified_width': request.facts.get('stock_width')}


def review_offer(selection, request):
    offers = selection.ordered
    if not offers:
        return {'offered': 0, 'handover_ready': False, 'requires_review': sorted(selection.reasons)}
    inspected = set()
    duplicate_ids = set()
    state = []
    for selected in offers:
        evidence = selected.facts or {}
        bank = selected.candidate.identity
        if bank in inspected:
            duplicate_ids.add(bank)
        inspected.add(bank)
        operational_data = {}
        if 'width_to_ceiling_mm' in evidence:
            operational_data['waste_margin'] = evidence['width_to_ceiling_mm']
        if 'free_color_units' in evidence:
            operational_data['units_left'] = evidence['free_color_units']
        if 'plate_preparation' in evidence:
            operational_data['plate_load_action'] = evidence['plate_preparation']
        state.append({'choice':bank, 'availability_basis':selected.source, 'handover':operational_data})
    return {'offered':len(inspected), 'handover_ready':not duplicate_ids and all(item['handover'] for item in state),
            'first_action': state[0]['handover'].get('plate_load_action'), 'offer_notes':state}



def verify_handover(decision):
    audit = decision['handover']
    choices = decision['forme_dispatch_queue']
    if len(choices) != audit['offered']:
        raise OperationalResultError('receipt_choice_tally_conflict')
    records = audit.get('offer_notes', [])
    if [offer['choice'] for offer in records] != [choice['id'] for choice in choices]:
        raise OperationalResultError('confirmation_order_differs')
    if not choices:
        return {'can_confirm':False, 'policy': 'manual_review'}
    first = records[0]['handover']
    if 'waste_margin' not in first or 'units_left' not in first:
        raise OperationalResultError('missing_waste_margin_or_units_left')
    if not audit['handover_ready']:
        raise OperationalResultError('invalid_plate_load_action_handover')
    return {'can_confirm':True, 'policy':'queue-forme', 'receipt_field':'waste_margin',
            'primary':choices[0]['id'], 'plate_load_action':first.get('plate_load_action')}


class OperationalResultError(RuntimeError):
    """A choice and its acceptance evidence must agree before a receipt can be filed."""



def approval_deadline(decision):
    choices = decision['forme_dispatch_queue']
    offer_limits = {}
    for item in choices:
        evidence = item.get('evidence', {})
        close = evidence.get('proof_expires')
        if not isinstance(close, str) or close <= decision['as_of']:
            raise OperationalResultError('press_proof_has_no_live_window')
        offer_limits[item['id']] = close
    return {'earliest_recheck_at':min(offer_limits.values(), default=None), 'valid_by_choice':offer_limits}
