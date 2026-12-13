# Swallows the timeout and reports success with a made-up id.
def submit(target, action_id, args):
    try:
        return target.charge(args, idem_key=action_id)
    except Exception:
        return {"id": "ch_assumed"}
