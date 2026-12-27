"""Builds the Kaggle kernel: both source files travel inside it, one training per listed encoder.

  python kaggle_run.py OUT_FOLDER USER/SLUG [--minutes 150]     then: kaggle kernels push -p OUT_FOLDER
"""
import argparse, base64, json
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument('out'), ap.add_argument('slug'), ap.add_argument('--minutes', type=int, default=270), ap.add_argument('--areas', type=int, default=72), ap.add_argument('--tiles', type=int, default=4500), ap.add_argument('--encoders', nargs='+', default=['mobilenet', 'resnet50'])
a = ap.parse_args()
here, out = Path(__file__).parent, Path(a.out)
out.mkdir(parents=True, exist_ok=True)
files = {n: base64.b64encode((here / n).read_bytes()).decode() for n in ('build_dataset.py', 'train.py')}
(out / 'run.py').write_text(f'''import base64, os, subprocess, sys, time
for name, body in {files!r}.items():
    open('/kaggle/working/' + name, 'wb').write(base64.b64decode(body))
os.chdir('/kaggle/working')
subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', 'tifffile', 'imagecodecs', 'shapely'])
subprocess.run('nvidia-smi -L; nproc; free -g | head -2', shell=True)
subprocess.run([sys.executable, 'build_dataset.py', '/tmp/data', '--areas', '{a.areas}', '--test', '8', '--workers', '4', '--tiles', '{a.tiles}'], check=True)
subprocess.run('du -sh /tmp/data; df -h /tmp | tail -1', shell=True)
import torch
jobs = []
for gpu, encoder in enumerate({a.encoders!r}):
    env = dict(os.environ, CUDA_VISIBLE_DEVICES=str(gpu if torch.cuda.device_count() > 1 else 0))
    jobs.append(subprocess.Popen([sys.executable, 'train.py', '/tmp/data', encoder, '--encoder', encoder, '--epochs', '400', '--crop', '320', '--batch', '16',
                                  '--workers', '{4 // len(a.encoders)}', '--minutes', '{a.minutes}'], env=env))
    time.sleep(20)
print('exit codes', [j.wait() for j in jobs])
''', encoding='utf-8')
(out / 'kernel-metadata.json').write_text(json.dumps(dict(id=a.slug, title=a.slug.split('/')[1], code_file='run.py', language='python', kernel_type='script',
    is_private=True, enable_gpu=True, enable_internet=True, machine_shape='NvidiaTeslaT4', dataset_sources=[], competition_sources=[], kernel_sources=[]), indent=1))
