"""Create one private, multi-cell GPU notebook. This command never submits it."""
import argparse
import ast
import base64
import json
import os
from pathlib import Path


def validate_notebook(notebook):
    """Validate nbformat 4 fields and every Python cell without optional notebook packages."""
    if notebook.get('nbformat') != 4 or notebook.get('nbformat_minor') != 5 or not isinstance(notebook.get('metadata'), dict):
        raise ValueError('Expected nbformat 4.5')
    ids = set()
    for index, cell in enumerate(notebook.get('cells', [])):
        if cell.get('cell_type') not in ('code', 'markdown') or not isinstance(cell.get('source'), str) or not isinstance(cell.get('metadata'), dict):
            raise ValueError('Malformed notebook cell')
        if cell.get('id') in ids or not isinstance(cell.get('id'), str):
            raise ValueError('Invalid or repeated cell id')
        ids.add(cell['id'])
        if cell['cell_type'] == 'code':
            if cell.get('execution_count') is not None or cell.get('outputs') != []:
                raise ValueError('Expected clean unexecuted code cells')
            ast.parse(cell['source'], filename=f'cell_{index}')
    if not ids:
        raise ValueError('Notebook has no cells')
    try:
        import nbformat
    except ImportError:
        return
    nbformat.validate(nbformat.from_dict(notebook))


RAW = ('Actueel_orthoHR.jpg', '2023_orthoHR.jpg', 'laser.npz', 'planes.json', 'area.json')


def worker(stage, root, split, city, number):
    """Isolate each area so the supervisor can end even a stalled network request."""
    import cv2
    import numpy as np
    cv2.setNumThreads(1)
    raw = Path(root) / 'raw' / split
    area = raw / f'{city}-{number}'
    if stage == 'download':
        from ml.roofdetail import fetch
        # fetch.one retries at a new location. Reject a leftover flight from an earlier attempt.
        origin, picture = {}, fetch.B.picture

        def track(layer, x0, y0):
            image = picture(layer, x0, y0)
            origin[layer] = (x0, y0)
            return image

        fetch.B.picture = track
        result = fetch.one((raw, city, int(number)))
        if result[2] == 'FAIL' or not all((area / name).is_file() and (area / name).stat().st_size for name in RAW):
            raise RuntimeError('Missing photo, height or plane data')
        for name in RAW[:2]:
            image = cv2.imread(str(area / name))
            if origin.get(Path(name).stem) != result[3:5] or image is None or image.shape[:2] != (3200, 3200):
                raise ValueError('Invalid photo ' + name)
        return
    from ml.roofdetail.labels import make
    from ml.roofdetail.spec import ROOF, bit
    pending = Path(root) / 'pending' / split / area.name
    for photo in RAW[:2]:
        data = make(area, photo)
        if not np.any(data['known'] & data['flags'] & bit(ROOF)):
            raise ValueError('No known roof in ' + photo)
        cache = pending / ('.labels_' + Path(photo).stem)
        cache.mkdir(parents=True, exist_ok=True)
        for key in ('image', 'flags', 'known', 'slope', 'plane'):
            np.save(cache / (key + '.npy'), data[key])
        del data
    # Only a complete pair of flights is visible to the training data loader.
    (pending / 'area.json').write_bytes((area / 'area.json').read_bytes())
    ready = Path(root) / split / area.name
    ready.parent.mkdir(exist_ok=True, parents=True)
    pending.rename(ready)


def run_stage(stage, jobs, data, results, minimum, deadline):
    import subprocess
    import sys
    import time
    from concurrent.futures import ThreadPoolExecutor
    download = stage == 'download'
    command = [sys.executable, '-c', 'import sys; from ml.roofdetail.kaggle_run import worker; worker(*sys.argv[1:])', stage, str(data)]

    def one(job):
        timeout = min(180 if download else 240, deadline - time.monotonic())
        if timeout <= 0:
            return 'stage deadline'
        try:
            subprocess.run(command + list(map(str, job)), timeout=timeout, check=True, capture_output=True)
        except subprocess.TimeoutExpired:
            return 'timeout'
        except OSError as e:
            return str(e)[:180]
        except subprocess.CalledProcessError as e:
            return e.stderr.decode('utf-8', 'replace').strip().splitlines()[-1][:180] if e.stderr.strip() else f'exit {e.returncode}'
        return None

    ready, missing = [], {}
    # Three download processes, four CPU label processes, with a hard timeout per job.
    with ThreadPoolExecutor(max_workers=3 if download else 4) as pool:
        for job, error in zip(jobs, pool.map(one, jobs)):
            name = f'{job[0]}/{job[1]}-{job[2]}'
            if error is None:
                ready.append(job)
            else:
                missing[name] = error
            print(stage, name, error or 'OK', flush=True)
    n = sum(job[0] == 'train' for job in ready)
    report = dict(complete=len(ready), train=n, dev=len(ready) - n, missing=missing)
    (results / (stage + '.json')).write_text(json.dumps(report, indent=2))
    print(stage, json.dumps(report), flush=True)
    if n < minimum or {city for split, city, _ in ready if split == 'dev'} != {'delft', 'eindhoven'}:
        raise RuntimeError(f'{stage}: need {minimum} training areas and both dev cities')
    return ready


def build(out, slug, minutes=270, areas=80):
    if 'KAGGLE_CONFIG_DIR' not in os.environ:
        raise ValueError('Set KAGGLE_CONFIG_DIR to the account folder authorized for this project')
    if len(slug.split('/')) != 2 or not all(slug.split('/')):
        raise ValueError('Kernel id must be ACCOUNT/SLUG')
    if areas < 1 or minutes < 1:
        raise ValueError('areas and minutes must be positive')
    root = Path(__file__).resolve().parents[2]
    paths = ['ml/roofdetail/' + p for p in ('spec.py', 'labels.py', 'objects.py', 'streets.py', 'train.py', 'fetch.py', 'kaggle_run.py')]
    paths += ['ml/roofsense/build_dataset.py']
    sources = {name: base64.b64encode((root / name).read_bytes()).decode('ascii') for name in paths}

    def md(source):
        return dict(cell_type='markdown', source=source, metadata={})

    def code(source):
        return dict(cell_type='code', source=source, metadata={}, execution_count=None, outputs=[])

    cells = [md('# Huấn luyện RoofDetail trên ảnh Hà Lan\nKết quả không đại diện cho mái Việt Nam. Vật dán chỉ dùng để đánh giá tổng hợp.'),
             md('## 1. Kiểm tra GPU và khởi động đồng hồ'),
             code("""import base64, json, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
deadline = time.monotonic() + 8 * 3600
os.environ.update(OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1')
import torch
assert torch.cuda.is_available(), 'A GPU is required'
work = Path(tempfile.mkdtemp(prefix='roofdetail-'))
""" + f"sources = {sources!r}\n" + """for name, value in sources.items():
    path = work / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(base64.b64decode(value))
sys.path.insert(0, str(work))
os.chdir(work)
data = work / 'data'
results = Path('/kaggle/working/results')
results.mkdir(parents=True, exist_ok=True)
from ml.roofdetail.kaggle_run import run_stage
# A separate process, so a broken GPU stops the run before any download.
subprocess.run([sys.executable, '-c', 'from ml.roofdetail.train import preflight; preflight()'], check=True, timeout=300)"""),
             md('## 2. Tải tối đa ba vùng cùng lúc\nMỗi vùng có hai chuyến bay. Ghi danh sách vùng thiếu và giữ riêng các thành phố đánh giá.'),
             code("""from ml.roofdetail import fetch
held_cities = {'delft', 'eindhoven', 'groningen', 'dordrecht'}
train_cities = sorted(set(fetch.B.TRAIN) - held_cities)
assert train_cities, 'No disjoint training cities'
""" + f"count = {int(areas)}\nminimum = {min(60, int(areas))}\n" + """jobs = [('dev', city, k) for city in ('delft', 'eindhoven') for k in range(2)]
jobs += [('train', train_cities[i % len(train_cities)], i // len(train_cities)) for i in range(count)]
downloaded = run_stage('download', jobs, data, results, minimum, deadline - 120 * 60)"""),
             md('## 3. Tạo nhãn với bốn tiến trình và chỉ nhận các vùng đủ nhãn'),
             code("ready = run_stage('labels', downloaded, data, results, minimum, deadline - 30 * 60)"),
             md('## 4. Huấn luyện và chọn trọng số trung bình tốt nhất trên tập đánh giá'),
             code(f"minutes = min({int(minutes)}, (deadline - time.monotonic()) / 60 - 12)\n" + """assert minutes > 0, 'Insufficient time for training and export'
command = [sys.executable, '-m', 'ml.roofdetail.train', str(data / 'train'), str(results), '--download-weights',
           '--threads', '2', '--workers', '4', '--batch', '16', '--minutes', str(minutes)]
subprocess.run(command, check=True, timeout=deadline - time.monotonic() - 120)"""),
             md('## 5. Kiểm tra mô hình, số vùng và hai bảng kết quả'),
             code("""required = ('download.json', 'labels.json', 'last.pt', 'best.pt', 'log.json', 'roofdetail.onnx', 'validation.jpg')
assert all((results / name).is_file() and (results / name).stat().st_size > 0 for name in required)
log = json.loads((results / 'log.json').read_text())
assert log['export']['max_abs_error'] <= 1e-3 and log['export']['bytes'] <= 14_000_000
assert log['steps'] >= log['best_step'] > 0 and log['batch'] == 16
assert len(log['train_areas']) == sum(s == 'train' for s, _, _ in ready) >= minimum
assert len(log['photos']) == 2 * len(log['train_areas'])
assert set(log['validation']) == {'real_labels', 'pasted_objects', 'streets'}
for table, values in log['validation'].items():
    assert values['pictures'] == (256 if table == 'streets' else log['args']['validation']) and values['object_area_m2'] > 0
    print(table, json.dumps(values))
print('Required outputs:', len(required), 'of', len(required))
os.chdir(results)
shutil.rmtree(work)
assert time.monotonic() < deadline, 'Eight-hour budget exceeded'
print('COMPLETE: all required steps passed')""")]
    for index, cell in enumerate(cells):
        cell['id'] = f'roofdetail-{index:02d}'
    nb = dict(nbformat=4, nbformat_minor=5, cells=cells, metadata={'kernelspec': {'display_name': 'Python 3', 'language': 'python', 'name': 'python3'}})
    validate_notebook(nb)
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    (out / 'run.ipynb').write_text(json.dumps(nb, ensure_ascii=False, indent=1), encoding='utf-8')
    metadata = dict(id=slug, title=slug.split('/')[-1], code_file='run.ipynb', language='python', kernel_type='notebook',
                    is_private=True, enable_gpu=True, enable_internet=True, machine_shape='NvidiaTeslaT4', dataset_sources=[], competition_sources=[], kernel_sources=[])
    (out / 'kernel-metadata.json').write_text(json.dumps(metadata, indent=2), encoding='utf-8')
    return out / 'run.ipynb'


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('out'); ap.add_argument('slug'); ap.add_argument('--minutes', type=int, default=270); ap.add_argument('--areas', type=int, default=80)
    args = ap.parse_args()
    if args.areas < 1 or args.minutes < 1:
        raise ValueError('areas and minutes must be positive')
    print('Notebook validated:', build(args.out, args.slug, args.minutes, args.areas))


if __name__ == '__main__':
    main()
