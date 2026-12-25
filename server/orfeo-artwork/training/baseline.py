"""Run from project root. Only the selected image and its short brief go to the formatter."""
import json, subprocess, base64, sys
from pathlib import Path
from account import MODEL
import tinker

ROOT = Path('.recovery/knight-motion')
REMOTE = """
import json,sys
from tml_renderers import chat,tinker as tt
from tml_renderers.renderers import Inkling2
data=json.load(sys.stdin)
r=Inkling2()
msgs=chat.OpenAIMessage.from_openai_chat_dicts(data['messages'])
spans,parser=r.render_for_completion(msgs)
if 'tokens' in data:
    print(r.tokenizer.decode(data['tokens']))
else:
    print(tt.token_spans_to_tinker_model_input(spans).model_dump_json())
"""

def format_remote(payload):
    return subprocess.check_output(['ssh','-o','BatchMode=yes','-i','.recovery/orfeo-cloud-ssh',
      'ubuntu@84.235.234.104', 'nice -n 15 ~/motion-prep/bin/python -c "' + REMOTE + '"'],
      input=json.dumps(payload).encode(),timeout=90).decode()

def sample(row):
    file = ROOT / f"base-{row['id']}.json"
    if file.exists():
        return
    image = base64.b64encode((ROOT / row['file']).read_bytes()).decode()
    prompt = f"""Direct a seamless 8-second motion cover for {row['album']} by {row['artist']}.
    Identify precise visual details in the art, then invent one animation that could only belong to it.
    Describe timing, depth, what stays still, loop closure and portrait vs square composition.
    Keep the design recognizable. Avoid arbitrary overlays. Answer in under 180 words."""
    data = dict(messages=[dict(role='user',content=[dict(type='text',text=prompt),
        dict(type='image_url', image_url={'url':'data:image/jpeg;base64,'+image})])])
    packed = tinker.ModelInput.model_validate_json(format_remote(data))
    client = tinker.ServiceClient().create_sampling_client(base_model=MODEL)
    reply = client.sample(prompt=packed,num_samples=1,
        sampling_params=tinker.SamplingParams(max_tokens=3072,temperature=0.7,stop=[200006])).result()
    data['tokens']=reply.sequences[0].tokens
    file.write_text(json.dumps(data['tokens']))
    file.with_suffix('.txt').write_text(format_remote(data), encoding='utf8')
    print('Saved', file)

if __name__ == '__main__':
    rows = [json.loads(x) for x in (ROOT/'holdout.jsonl').read_text(encoding='utf8').splitlines()]
    sample(rows[int(sys.argv[1]) if len(sys.argv)>1 else 0])
