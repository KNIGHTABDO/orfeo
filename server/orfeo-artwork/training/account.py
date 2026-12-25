"""Read-only Tinker preflight. Never print credentials, account IDs or other projects."""
import tinker

MODEL = 'thinkingmachines/Inkling-2-Mini:peft:65536:free'

def inventory(service):
    rest = service.create_rest_client()
    checkpoints = []
    while True:
        page = rest.list_user_checkpoints(limit=100, offset=len(checkpoints)).result()
        checkpoints.extend(page.checkpoints)
        if not page.checkpoints or not page.cursor or len(checkpoints) >= page.cursor.total_count:
            break
    total = sum(c.size_bytes or 0 for c in checkpoints)
    unknown = sum(c.size_bytes is None for c in checkpoints)
    print(len(checkpoints), 'checkpoints,', round(total/1e9, 3), 'GB known,', unknown, 'unknown sizes')
    return total, unknown

if __name__ == '__main__':
    service = tinker.ServiceClient()
    inventory(service)
    print('Free model listed:', any(m.model_name == MODEL for m in service.get_server_capabilities().supported_models))
