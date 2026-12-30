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


def build(out, slug, minutes=270, areas=80):
    if not os.environ.get('KAGGLE_CONFIG_DIR'):
        raise ValueError('Set KAGGLE_CONFIG_DIR to the account folder authorized for this project')
    if '/' not in slug or not all(slug.split('/')):
        raise ValueError('Kernel id must be ACCOUNT/SLUG')
    root = Path(__file__).resolve().parents[2]
    paths = ['ml/roofdetail/' + p for p in ('spec.py', 'labels.py', 'objects.py', 'train.py', 'fetch.py')]
    paths += ['ml/roofsense/build_dataset.py']
    sources = {name: base64.b64encode((root / name).read_bytes()).decode('ascii') for name in paths}
    def md(source):
        return dict(cell_type='markdown', source=source, metadata={})
    def code(source):
        return dict(cell_type='code', source=source, metadata={}, execution_count=None, outputs=[])
    cells = [md('# RoofDetail: huấn luyện ảnh mái nhìn gần\nDữ liệu Hà Lan không đại diện cho độ chính xác tại Việt Nam. Điểm vật dán chỉ là thử nghiệm tổng hợp.'),
             md('## 1. Mã nguồn và GPU'),
             code("import base64, json, os, shutil, subprocess, sys\nfrom pathlib import Path\nfrom concurrent.futures import ThreadPoolExecutor\nimport torch\nassert torch.cuda.is_available(), 'A GPU is required'\nwork = Path('/tmp/roofdetail-source')\nwork.mkdir(parents=True, exist_ok=True)\n" +
                  f"sources = {sources!r}\n" +
                  "for name, value in sources.items():\n    path = work / name\n    path.parent.mkdir(parents=True, exist_ok=True)\n    path.write_bytes(base64.b64decode(value))\nsys.path.insert(0, str(work))\nos.chdir(work)\ndata = Path('/tmp/roofdetail-data')\nresults = Path('/kaggle/working/results')\nresults.mkdir(parents=True, exist_ok=True)"),
             md('## 2. Tải các vùng huấn luyện, ba vùng cùng lúc\nHai chuyến bay cho mỗi vùng; thành phố đánh giá được loại khỏi tập huấn luyện.'),
             code("from ml.roofdetail import fetch\nheld_cities = {'delft', 'eindhoven', 'groningen', 'dordrecht'}\ntrain_cities = sorted(set(fetch.B.TRAIN) - held_cities)\nassert train_cities, 'No disjoint training cities'\n" +
                  f"jobs = [(data / 'train', train_cities[i % len(train_cities)], i // len(train_cities)) for i in range({int(areas)})]\n" +
                  "jobs += [(data / 'dev', city, 0) for city in ('delft', 'eindhoven')]\nwith ThreadPoolExecutor(max_workers=3) as pool:\n    reports = list(pool.map(fetch.one, jobs))\nfor report in reports:\n    print(report)\nassert all(len(report) > 2 and report[2] != 'FAIL' for report in reports), 'A required fetch failed'\nfor folder, city, number in jobs:\n    area = folder / f'{city}-{number}'\n    assert all((area / name).is_file() for name in ('Actueel_orthoHR.jpg', '2023_orthoHR.jpg', 'laser.npz', 'planes.json', 'area.json')), f'Incomplete area: {area.name}'"),
             md('## 3. Tạo nhãn có mặt nạ chưa biết, lần lượt từng ảnh'),
             code("import gc, numpy as np\nfrom ml.roofdetail.labels import make\nfor split in ('train', 'dev'):\n    for area in sorted((data / split).iterdir()):\n        for photo in ('Actueel_orthoHR.jpg', '2023_orthoHR.jpg'):\n            labels = make(area, photo)\n            cache = area / ('.labels_' + Path(photo).stem)\n            cache.mkdir(exist_ok=True)\n            for key in ('image', 'flags', 'known', 'slope', 'plane'):\n                np.save(cache / (key + '.npy'), labels[key])\n            assert np.any(labels['known']), f'No known labels: {area.name}/{photo}'\n            del labels\n            gc.collect()\n        print('labels', split, area.name, flush=True)"),
             md('## 4. Huấn luyện, tiếp tục từ last.pt nếu có'),
             code("command = [sys.executable, '-m', 'ml.roofdetail.train', str(data / 'train'), str(results), '--download-weights', '--threads', '2', '--minutes', " + repr(str(minutes)) + "]\nsubprocess.run(command, check=True)"),
             md('## 5. Kiểm tra bắt buộc và chỉ giữ kết quả'),
             code("required = ('last.pt', 'log.json', 'roofdetail.onnx', 'validation.jpg')\nassert all((results / name).is_file() and (results / name).stat().st_size > 0 for name in required)\nlog = json.loads((results / 'log.json').read_text())\nassert log['export']['max_abs_error'] <= 1e-3\nassert log['export']['bytes'] <= 14_000_000\nassert log['steps'] > 0\nassert set(log['validation']) == {'real_labels', 'pasted_objects'}\nfor table, values in log['validation'].items():\n    print(table, json.dumps(values))\nprint('Required outputs:', len(required), 'of', len(required))\nshutil.rmtree(data)\nshutil.rmtree(work)\nprint('COMPLETE: all required steps passed')")]
    for index, cell in enumerate(cells):
        cell['id'] = f'roofdetail-{index:02d}'
    nb = dict(nbformat=4, nbformat_minor=5, cells=cells, metadata={'kernelspec': {'display_name': 'Python 3', 'language': 'python', 'name': 'python3'}})
    validate_notebook(nb)
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    (out / 'run.ipynb').write_text(json.dumps(nb, ensure_ascii=False, indent=1), encoding='utf-8')
    metadata = dict(id=slug, title=slug.split('/')[-1], code_file='run.ipynb', language='python', kernel_type='notebook',
                    is_private=True, enable_gpu=True, enable_internet=True, dataset_sources=[], competition_sources=[], kernel_sources=[])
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
