"""Evaluasi klasifikasi tutupan lahan Palu terhadap anotasi OpenEarthMap."""
import argparse
import csv
import hashlib
import io
import json
import zipfile
from collections import Counter
from pathlib import Path

import numpy as np
import rasterio
from rasterio.features import shapes, geometry_mask
from rasterio.io import MemoryFile
from scipy import ndimage
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import confusion_matrix, cohen_kappa_score
from shapely.geometry import shape, mapping, box
from shapely import STRtree
import shapely
from pyproj import Transformer
from PIL import Image

ROOT = Path(__file__).resolve().parent
NAMES = {1: 'Bangunan', 2: 'Vegetasi', 3: 'Lahan lainnya'}
COLORS = {1: '#974611', 2: '#245b3b', 3: '#52677b'}
SEED = 1314
PARAMETERS = dict(n_estimators=80, max_depth=20, min_samples_leaf=3,
                  max_features=0.7, n_jobs=4, random_state=SEED)
UTM = Transformer.from_crs(4326, 32750, always_xy=True)
WGS = Transformer.from_crs(32750, 4326, always_xy=True)


def write_csv(path, records):
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)


def quality_audit(result, references, predictions, scenes):
    """Audit atribut dan cakupan poligon asli, sebelum penyederhanaan tampilan."""
    completeness = []
    for layer_name, records, fields in [
        ('Referensi', references, ['id', 'tile', 'category', 'area_m2']),
        ('Hasil model', predictions, ['id', 'tile', 'category', 'area_m2']),
        ('Sampel klasifikasi', result['classification_samples'],
         ['sampel', 'citra', 'id_referensi', 'kelas_referensi', 'kelas_hasil', 'luas_m2', 'lon', 'lat']),
        ('Sampel posisi', result['position_samples'],
         ['sampel', 'citra', 'id_referensi', 'id_hasil', 'x_referensi_m', 'y_referensi_m', 'x_hasil_m', 'y_hasil_m'])
    ]:
        for field in fields:
            def present(value):
                return value is not None and value != '' and not (
                    isinstance(value, (float, np.floating)) and not np.isfinite(value))
            filled = sum(present(r.get(field)) for r in records)
            completeness.append(dict(dataset=layer_name, field=field, total=len(records),
                                     filled=filled, missing=len(records)-filled,
                                     ratio=filled/len(records)))
    topology, issues, issue_features = [], [], []
    def polygon_parts(geom):
        if geom.is_empty:
            return []
        if geom.geom_type == 'Polygon':
            return [geom]
        return [p for g in getattr(geom, 'geoms', []) for p in polygon_parts(g)]
    def add_issue(layer_name, tile, kind, geom, related=''):
        for part in polygon_parts(geom):
            if part.area <= .01:
                continue
            issue_id = 'T'+str(len(issues)+1).zfill(5)
            row = dict(id=issue_id, dataset=layer_name, citra=tile, jenis=kind,
                       luas_m2=float(part.area), objek=related)
            issues.append(row)
            issue_features.append(dict(type='Feature', properties=row,
                geometry=mapping(shapely.transform(part, WGS.transform, interleaved=False))))
    for scene in scenes:
        tile = scene['tile']
        # Domain adalah semua piksel berlabel, bukan seluruh persegi citra/nodata.
        for layer_name, raster, kept in [
            ('Referensi', scene['label'], references),
            ('Hasil model', scene['prediction'], predictions)
        ]:
            raw, invalid_before = [], 0
            for geom, value in shapes(raster, mask=raster > 0,
                                      transform=scene['transform'], connectivity=4):
                g = shapely.transform(shape(geom), UTM.transform, interleaved=False)
                invalid_before += int(not g.is_valid)
                raw.append(shapely.make_valid(g) if not g.is_valid else g)
            selected = [r for r in kept if r['tile'] == tile]
            geoms = [r['utm'] for r in selected]
            domain = shapely.union_all(raw)
            coverage = shapely.union_all(geoms)
            gaps = domain.difference(coverage)
            gap_parts = [g for g in polygon_parts(gaps) if g.area > .01]
            small = [g for g in raw if g.area < 4]
            for g in gap_parts:
                add_issue(layer_name, tile, 'gap', g)
            for g in small:
                add_issue(layer_name, tile, 'kandidat_sliver_dikeluarkan', g)
            tree = STRtree(geoms)
            overlap_parts = []
            for i, g in enumerate(geoms):
                for j in tree.query(g, predicate='intersects'):
                    if int(j) <= i:
                        continue
                    intersection = g.intersection(geoms[int(j)])
                    parts = [p for p in polygon_parts(intersection) if p.area > .01]
                    if parts:
                        overlap_parts.extend(parts)
                        add_issue(layer_name, tile, 'overlap', intersection,
                                  selected[i]['id']+' / '+selected[int(j)]['id'])
            ids = [r['id'] for r in selected]
            topology.append(dict(dataset=layer_name, citra=tile, polygons=len(geoms),
                invalid_before_repair=invalid_before,
                invalid_after_repair=sum(not g.is_valid for g in geoms),
                duplicate_ids=len(ids)-len(set(ids)),
                duplicate_geometries=len(geoms)-len({shapely.to_wkb(shapely.normalize(g)) for g in geoms}),
                domain_m2=float(domain.area), coverage_m2=float(coverage.area),
                coverage_ratio=float(coverage.intersection(domain).area/domain.area),
                overlap_count=len(overlap_parts), overlap_m2=float(sum(g.area for g in overlap_parts)),
                gap_count=len(gap_parts), gap_m2=float(sum(g.area for g in gap_parts)),
                excluded_sliver_candidates=len(small), excluded_sliver_m2=float(sum(g.area for g in small)),
                retained_sliver_candidates=sum(g.area < 4 for g in geoms),
                known_pixels=int(np.sum(raster > 0)), nodata_pixels=int(np.sum(raster == 0))))
    return dict(
        completeness=completeness, topology=topology,
        required_attributes_total=sum(r['total'] for r in completeness),
        required_attributes_filled=sum(r['filled'] for r in completeness),
        attribute_completeness=sum(r['filled'] for r in completeness)/sum(r['total'] for r in completeness),
        thresholds=dict(min_polygon_m2=4, numerical_area_tolerance_m2=.01,
                        completeness_ratio=1, overlap_count=0, invalid_geometry_count=0,
                        duplicate_id_count=0, gap_m2=0),
        note='Audit geometri asli dalam EPSG:32750. Gap dihitung di dalam domain piksel berlabel. '
             'Kandidat sliver didefinisikan sebagai komponen raster <4 m², bukan bukti bahwa '
             'semua objek kecil salah. Gap dan kandidat sliver dapat menunjuk area yang sama; '
             'keduanya tidak dijumlahkan. Nodata dikecualikan. Fragmen <=0,01 m² diabaikan sebagai toleransi numerik.',
        issues=issues, issue_layer=dict(type='FeatureCollection', features=issue_features))


def recode(label):
    out = np.zeros(label.shape, dtype=np.uint8)
    out[label == 8] = 1
    out[np.isin(label, [2, 5, 7])] = 2
    out[np.isin(label, [1, 3, 4, 6])] = 3
    return out


def features(rgb):
    a = rgb.astype(np.float32) / 255
    items = [a[:, :, i] for i in range(3)]
    for window in (7, 21):
        for band in range(3):
            x = a[:, :, band]
            mean = ndimage.uniform_filter(x, size=window, mode='reflect')
            sd = np.sqrt(np.maximum(0, ndimage.uniform_filter(x*x, size=window, mode='reflect') - mean*mean))
            items.extend([mean, sd])
    total = a.sum(axis=2) + 1e-6
    items.extend([a[:, :, 1]/total, (2*a[:, :, 1]-a[:, :, 0]-a[:, :, 2]),
                  a.max(axis=2)-a.min(axis=2), a.mean(axis=2)])
    return np.stack(items, axis=2)


def load_scene(archive, item):
    arrays = []
    for suffix in ('rgb', 'label'):
        name = item['tile'].replace('.tif', '-' + suffix + '.tif')
        data = archive.read(name)
        if hashlib.sha256(data).hexdigest() != item['sha256'][suffix]:
            raise ValueError('Hash tidak sesuai: ' + name)
        with MemoryFile(data) as mem, mem.open() as ds:
            array = ds.read()
            if suffix == 'label':
                transform, bounds, crs = ds.transform, ds.bounds, ds.crs
            arrays.append(array)
    if crs.to_epsg() != 4326 or arrays[0].shape[1:] != arrays[1].shape[1:]:
        raise ValueError('CRS/dimensi sumber tidak sesuai')
    return dict(tile=item['tile'], split=item['split'], rgb=arrays[0].transpose(1, 2, 0),
                label=recode(arrays[1][0]), transform=transform, bounds=tuple(bounds))


def polygons(label, transform, tile):
    records = []
    for geom, value in shapes(label, mask=label > 0, transform=transform, connectivity=4):
        g = shape(geom)
        projected = shapely.transform(g, UTM.transform, interleaved=False)
        if not projected.is_valid:
            projected = shapely.make_valid(projected)
            g = shapely.transform(projected, WGS.transform, interleaved=False)
        if projected.area < 4:
            continue
        records.append(dict(tile=tile, category=int(value), geometry=g, utm=projected,
                            area_m2=projected.area))
    records.sort(key=lambda r: (r['category'], r['geometry'].bounds))
    for i, r in enumerate(records):
        r['id'] = tile.replace('.tif', '') + '-' + str(i + 1).zfill(4)
    return records


def dominant(pred, geometry, transform):
    mask = geometry_mask([mapping(geometry)], out_shape=pred.shape, transform=transform, invert=True)
    values = pred[mask]
    if not len(values):
        raise ValueError('Poligon sampel tidak memiliki piksel')
    return int(np.bincount(values, minlength=4)[1:].argmax() + 1)


def classify_metrics(rows):
    truth = [r['kelas_referensi'] for r in rows]
    pred = [r['kelas_hasil'] for r in rows]
    matrix = confusion_matrix(truth, pred, labels=[1, 2, 3])
    n = int(matrix.sum()); diag = int(np.trace(matrix))
    rt = matrix.sum(axis=1); ct = matrix.sum(axis=0)
    pe = float((rt * ct).sum()/n**2)
    result = dict(n=n, matrix=matrix.tolist(), correct=diag, oa=diag/n, pe=pe,
                  kappa=(diag/n-pe)/(1-pe),
                  per_class=[dict(code=k, name=NAMES[k], n_reference=int(rt[k-1]),
                                  n_predicted=int(ct[k-1]),
                                  pa=float(matrix[k-1, k-1]/rt[k-1]) if rt[k-1] else None,
                                  ua=float(matrix[k-1, k-1]/ct[k-1]) if ct[k-1] else None)
                             for k in [1, 2, 3]])
    assert np.isclose(result['kappa'], cohen_kappa_score(truth, pred, labels=[1, 2, 3]))
    return result


def position_metrics(rows):
    dx = np.array([r['x_hasil_m']-r['x_referensi_m'] for r in rows])
    dy = np.array([r['y_hasil_m']-r['y_referensi_m'] for r in rows])
    radius = np.hypot(dx, dy)
    rx, ry = np.sqrt(np.mean(dx**2)), np.sqrt(np.mean(dy**2))
    rmse = float(np.sqrt(np.mean(dx**2+dy**2)))
    xy = np.array([[r['x_referensi_m'],r['y_referensi_m']] for r in rows])
    distance = np.sum((xy[:,None,:]-xy[None,:,:])**2, axis=2)
    np.fill_diagonal(distance, np.inf)
    weights = np.zeros(distance.shape, dtype=bool)
    for i in range(len(rows)):
        weights[i, np.argsort(distance[i], kind='stable')[:4]] = True
    weights = (weights | weights.T).astype(float)
    z = radius-radius.mean(); denominator = float(z @ z)
    factor = len(rows)/weights.sum()
    moran = float(factor*(z @ weights @ z)/denominator)
    expected = -1/(len(rows)-1)
    random = np.random.default_rng(SEED)
    permutation_values = []
    for _ in range(999):
        permuted = random.permutation(z)
        permutation_values.append(float(factor*(permuted @ weights @ permuted)/denominator))
    p_value = (1+sum(abs(v-expected) >= abs(moran-expected) for v in permutation_values))/1000
    return dict(n=len(rows), rmse_x_m=float(rx), rmse_y_m=float(ry), rmse_2d_m=rmse,
                ce90_m=1.5175*rmse, p90_empiris_m=float(np.sort(radius)[int(np.ceil(.9*len(rows)))-1]),
                sum_dx2=float(np.sum(dx**2)), sum_dy2=float(np.sum(dy**2)),
                bias_x_m=float(dx.mean()), bias_y_m=float(dy.mean()),
                sd_x_m=float(dx.std()), sd_y_m=float(dy.std()),
                corr_xy=float(np.corrcoef(dx, dy)[0, 1]),
                maximum_m=float(radius.max()), moran_i_radial=moran,
                moran_p_permutation=p_value, moran_permutations=999)


def evaluate(output):
    output.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(SEED)
    with zipfile.ZipFile(ROOT/'data-palu.zip') as archive:
        manifest = json.loads(archive.read('sumber.json'))
        scenes = [load_scene(archive, item) for item in manifest['tiles']]
    training = [s for s in scenes if s['split'] == 'train']
    testing = [s for s in scenes if s['split'] == 'validation']
    for a in training:
        for b in testing:
            assert box(*a['bounds']).intersection(box(*b['bounds'])).area == 0
    x, y = [], []
    for scene in training:
        f = features(scene['rgb']).reshape(-1, 19)
        target = scene['label'].ravel()
        for k in [1, 2, 3]:
            idx = np.flatnonzero(target == k)
            chosen = rng.choice(idx, size=min(len(idx), 6000), replace=False)
            x.append(f[chosen]); y.append(target[chosen])
    x = np.concatenate(x); y = np.concatenate(y)
    print('Latihan model:', len(x), 'piksel dari', len(training), 'citra', flush=True)
    model = RandomForestClassifier(**PARAMETERS)
    model.fit(x, y)
    references, predictions = [], []
    scene_lookup = {}
    for scene in testing:
        tile = scene['tile']; scene_lookup[tile] = scene
        f = features(scene['rgb']).reshape(-1, 19)
        pred = model.predict(f).reshape(scene['label'].shape).astype(np.uint8)
        pred = ndimage.median_filter(pred, size=3, mode='nearest')
        pred[scene['label'] == 0] = 0
        scene['prediction'] = pred
        refs = polygons(scene['label'], scene['transform'], tile)
        preds = polygons(pred, scene['transform'], tile)
        references.extend(refs); predictions.extend(preds)
        Image.fromarray(scene['rgb']).save(output/(tile.replace('.tif', '.jpg')), quality=88)
        print('Uji:', tile, 'referensi', len(refs), 'hasil', len(preds), flush=True)
    samples, sample_features = [], []
    for k, quota in [(1, 40), (2, 30), (3, 30)]:
        pool = [r for r in references if r['category'] == k]
        chosen = rng.choice(len(pool), size=quota, replace=False)
        for idx in chosen:
            ref = pool[int(idx)]; scene = scene_lookup[ref['tile']]
            observed = dominant(scene['prediction'], ref['geometry'], scene['transform'])
            c = ref['geometry'].representative_point()
            row = dict(sampel='K'+str(len(samples)+1).zfill(3), citra=ref['tile'],
                       id_referensi=ref['id'], kelas_referensi=k, nama_referensi=NAMES[k],
                       kelas_hasil=observed, nama_hasil=NAMES[observed],
                       sesuai=int(k == observed), luas_m2=ref['area_m2'], lon=c.x, lat=c.y)
            samples.append(row)
            sample_features.append(dict(type='Feature', properties=row,
                                        geometry=mapping(ref['geometry'].simplify(.000001, preserve_topology=True))))
    matches = []
    for scene in testing:
        tile = scene['tile']
        a = [r for r in references if r['tile'] == tile and r['category'] == 1]
        b = [r for r in predictions if r['tile'] == tile and r['category'] == 1]
        tree = STRtree([r['utm'] for r in b])
        possible = []
        for i, ref in enumerate(a):
            if ref['geometry'].intersects(box(*scene['bounds']).boundary):
                continue
            for j in tree.query(ref['utm'], predicate='intersects'):
                observed = b[int(j)]
                if observed['geometry'].intersects(box(*scene['bounds']).boundary):
                    continue
                intersection = ref['utm'].intersection(observed['utm']).area
                iou = intersection/(ref['area_m2']+observed['area_m2']-intersection)
                if iou >= .25:
                    possible.append((float(iou), i, int(j)))
        best_a, best_b = {}, {}
        for item in sorted(possible, reverse=True):
            _, i, j = item
            best_a.setdefault(i, item); best_b.setdefault(j, item)
        for i, item in sorted(best_a.items()):
            iou, _, j = item
            if best_b[j] != item:
                continue
            matches.append((a[i], b[j], iou))
    if len(matches) < 50:
        raise ValueError(f'Hanya {len(matches)} pasangan bangunan; perlu minimal 50')
    positions = []
    # Sampel posisi dibagi menurut citra, lalu dipilih acak, tanpa menyortir besar error.
    quotas = [25, 25]
    if any(sum(a['tile'] == s['tile'] for a,b,c in matches) < 25 for s in testing):
        raise ValueError('Kurang dari 25 pasangan pada salah satu citra uji')
    for scene, quota in zip(testing, quotas):
        pool = [m for m in matches if m[0]['tile'] == scene['tile']]
        for idx in rng.choice(len(pool), size=quota, replace=False):
            ref, observed, iou = pool[int(idx)]
            a, b = ref['utm'].centroid, observed['utm'].centroid
            lon_a, lat_a = WGS.transform(a.x, a.y); lon_b, lat_b = WGS.transform(b.x, b.y)
            dx, dy = b.x-a.x, b.y-a.y
            positions.append(dict(sampel='P'+str(len(positions)+1).zfill(3), citra=ref['tile'],
                                  id_referensi=ref['id'], id_hasil=observed['id'], iou=iou,
                                  x_referensi_m=a.x, y_referensi_m=a.y, x_hasil_m=b.x, y_hasil_m=b.y,
                                  dx_m=dx, dy_m=dy, dx2_m2=dx*dx, dy2_m2=dy*dy,
                                  error_m=float(np.hypot(dx,dy)), lon_referensi=lon_a,
                                  lat_referensi=lat_a, lon_hasil=lon_b, lat_hasil=lat_b))
    cm = classify_metrics(samples); pm = position_metrics(positions)
    all_ref_buildings = sum(r['category'] == 1 for r in references)
    summary = dict(title='Evaluasi Kualitas Pemetaan Tutupan Lahan Palu', evaluated='2026-12-03',
                   location='Palu, Sulawesi Tengah, Indonesia', source=manifest,
                   train_tiles=[s['tile'] for s in training], test_tiles=[s['tile'] for s in testing],
                   training_pixels=len(y), training_counts={str(k):int(np.sum(y==k)) for k in [1,2,3]},
                   parameters=PARAMETERS, seed=SEED, classes=NAMES,
                   classifier_metrics=cm, position_metrics=pm,
                   reference_polygons=len(references), predicted_polygons=len(predictions),
                   reference_buildings=all_ref_buildings, matched_buildings=len(matches),
                   match_iou_threshold=.25, min_polygon_area_m2=4,
                   reference_class_counts=dict(Counter(r['category'] for r in references)),
                   proposed_scale=2500, proposed_tolerance_m=1.25,
                   classification_quotas={'Bangunan':40,'Vegetasi':30,'Lahan lainnya':30})
    def layer(records):
        return dict(type='FeatureCollection', features=[dict(type='Feature',
                    properties=dict(id=r['id'], tile=r['tile'], category=r['category'],
                                    name=NAMES[r['category']], area_m2=r['area_m2']),
                    geometry=mapping(r['geometry'].simplify(.000002, preserve_topology=True))) for r in records])
    result = dict(summary=summary, classification_samples=samples, position_samples=positions,
                  sample_layer=dict(type='FeatureCollection', features=sample_features),
                  reference_layer=layer(references), predicted_layer=layer(predictions),
                  scenes=[dict(id=s['tile'], image=s['tile'].replace('.tif','.jpg'),
                               bounds=list(s['bounds'])) for s in testing])
    audit = quality_audit(result, references, predictions, testing)
    result['topology_layer'] = audit.pop('issue_layer')
    audit.pop('issues')
    summary['quality_audit'] = audit
    write_csv(output/'kelengkapan-atribut.csv', audit['completeness'])
    write_csv(output/'audit-topologi.csv', audit['topology'])
    (output/'temuan-topologi.geojson').write_text(
        json.dumps(result['topology_layer'], ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    (output/'hasil-palu.js').write_text('window.PALU_DATA = '+json.dumps(result,ensure_ascii=False,separators=(',',':'))+';\n',encoding='utf-8')
    write_csv(output/'uji-klasifikasi.csv', samples)
    write_csv(output/'uji-posisi.csv', positions)
    (output/'ringkasan.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(classification=cm,position=pm,matched=len(matches),reference_buildings=all_ref_buildings),indent=2),flush=True)
    return result


def report_flow(result):
    s = result['summary']; c = s['classifier_metrics']; p = s['position_metrics']
    fmt = lambda x, n=2: f'{x:.{n}f}'.replace('.', ',')
    pct = lambda x: fmt(100*x)+'%'
    flow = []
    add = lambda text, kind='body': flow.append((kind, text))
    tab = lambda headers, rows, fractions: flow.append(('table', (headers, rows, fractions)))
    add('KETEPATAN PETA BANGUNAN, VEGETASI,<br/>DAN LAHAN LAINNYA DI KOTA PALU', 'title')
    add('Materi 13-14: Evaluasi Kualitas Data dan Hasil Analisis<br/>'
        'Elaine Keisha Marsaulina Pasaribu | NIM 241712057<br/>'
        'Teknik Informatika, Universitas Sumatera Utara<br/>'
        'Dosen: Dr. Syahriol Sitorus, M.IT')
    add('1. Tujuan dan Data yang Digunakan', 'heading')
    add('Proyek ini memeriksa apakah program mengenali bangunan, tumbuhan, dan '
        'lahan lainnya dengan benar pada dua cuplikan gambar satelit Kota Palu. '
        'Jenis penutup permukaan bumi ini disebut tutupan lahan. Yang diperiksa '
        'adalah jenis setiap area dan posisi pusat bangunan.')
    add('Gambar satelit berasal dari xBD/Maxar. Salinan gambar berwarna (RGB) '
        'diunduh dari dataset OpenEarthMap milik ISP Universitat de Valencia '
        'di Hugging Face. Penanda pembanding diambil dari rilis resmi OpenEarthMap '
        'di Zenodo. Penanda tersebut dibuat manusia untuk menunjukkan jenis '
        'setiap bagian gambar. Tautan sumber terdapat pada bagian akhir laporan.')
    add('1.1 Pemisahan data latihan dan pengujian', 'subheading')
    tab(['Penggunaan', 'Data'], [
        ['Belajar dari contoh', '5 gambar: palu_2, palu_3, palu_10, palu_14, palu_16'],
        ['Pengujian', '2 citra: palu_12 dan palu_17'],
        ['Sampel klasifikasi', '100 poligon: 40 bangunan, 30 vegetasi, 30 lahan lainnya'],
        ['Sampel posisi', '50 pusat bangunan: 25 dari setiap citra uji'],
    ], [.36, .64])
    add('Program Random Forest belajar dari warna dan tekstur 90.000 bagian '
        'kecil gambar, yang disebut piksel. Lokasi gambar untuk belajar berbeda '
        'dari lokasi gambar pengujian. Jawaban pada gambar pengujian tidak '
        'diberikan saat program belajar. Pengaturan program ditetapkan sebelum pengujian.')
    add('1.2 Kelas yang diperiksa', 'subheading')
    add('Label asli dikelompokkan menjadi tiga kelas: bangunan; vegetasi, yang '
        'mencakup pohon, rumput, dan lahan pertanian; serta lahan lainnya, yang '
        'mencakup jalan, permukaan terbangun selain bangunan, tanah terbuka, dan air. '
        'Poligon berarti area pada peta yang memiliki batas. Sampel diambil '
        'dari area yang ditandai manusia.')

    add('', 'pagebreak')
    add('2. Hasil Pengujian Klasifikasi', 'heading')
    add('Baris tabel menunjukkan jenis area menurut penanda manusia '
        '(referensi/pembanding). Kolom menunjukkan jenis menurut program. '
        'Jenis hasil ditentukan dari prediksi yang paling banyak di dalam area '
        'sampel. Angka diagonal, dari kiri atas ke kanan bawah, adalah hasil yang benar.')
    matrix = c['matrix']
    rows = [[NAMES[i+1]]+list(row)+[sum(row)] for i, row in enumerate(matrix)]
    cols = np.sum(matrix, axis=0).tolist()
    rows.append(['Jumlah']+cols+[c['n']])
    tab(['Referensi / hasil', 'Bangunan', 'Vegetasi', 'Lainnya', 'Jumlah'], rows,
        [.32, .18, .17, .17, .16])
    add('2.1 Overall Accuracy dan Kappa', 'subheading')
    diagonal = ' + '.join(str(matrix[i][i]) for i in range(3))
    marginal = ' + '.join(str(sum(matrix[i]))+' × '+str(cols[i]) for i in range(3))
    add('Overall Accuracy (OA) adalah persentase seluruh sampel yang jenisnya '
        'dikenali dengan benar. Rumus umum: <b>OA = jumlah sampel benar / '
        'seluruh sampel × 100%</b>. Jumlah benar = '+diagonal+' = '+str(c['correct'])+'. '
        'OA = '+str(c['correct'])+'/'+str(c['n'])+' × 100% = <b>'+pct(c['oa'])+'</b>.')
    add('Kappa mengukur kecocokan program dan pembanding setelah memperhitungkan '
        'kemungkinan cocok secara kebetulan. Rumus umum: <b>Kappa = (Po − Pe) / '
        '(1 − Pe)</b>. Po adalah OA dalam desimal; Pe adalah jumlah hasil kali '
        'total setiap baris dan kolom, dibagi jumlah sampel kuadrat. '
        'Pe = ('+marginal+')/100² = '+fmt(c['pe'], 4)+'. '
        'Kappa = ('+fmt(c['oa'], 4)+' - '+fmt(c['pe'], 4)+')/(1 - '+fmt(c['pe'], 4)+') '
        '= <b>'+fmt(c['kappa'], 4)+'</b>.')
    add('2.2 Ketepatan setiap kelas', 'subheading')
    tab(['Kelas', 'PA', 'UA'], [[r['name'], pct(r['pa']), pct(r['ua'])]
                               for r in c['per_class']], [.50, .25, .25])
    add('Producer Accuracy (PA) menunjukkan berapa banyak area suatu jenis pada '
        'pembanding yang dikenali dengan benar. <b>PA = jumlah benar / total '
        'jenis itu pada pembanding × 100%</b>. User Accuracy (UA) menunjukkan '
        'berapa banyak label suatu jenis dari program yang ternyata benar. '
        '<b>UA = jumlah benar / total label jenis itu dari program × 100%</b>. Contoh vegetasi: '
        'PA = 25/30 × 100% = 83,33%; UA = 25/38 × 100% = 65,79%. Jadi, sebagian hasil berlabel '
        'vegetasi sebenarnya termasuk kelas lain.')
    add('Hasil belum mencapai contoh target materi, yaitu OA minimal 85% dan Kappa '
        'minimal 0,80. Kesalahan terbanyak adalah 13 poligon lahan lainnya yang '
        'dipetakan sebagai vegetasi. Hasil tersebut dilaporkan apa adanya. '
        'OA di sini berlaku untuk 100 poligon sampel, bukan persentase luas seluruh Palu.')

    add('', 'pagebreak')
    add('3. Hasil Pengujian Posisi', 'heading')
    add('Titik pusat bangunan hasil program dibandingkan dengan penanda manusia. '
        'Koordinat memakai WGS84/UTM zona 50 Selatan (EPSG:32750), '
        'sehingga selisih posisi dihitung dalam meter.')
    add('Bangunan dipasangkan jika saling paling cocok, perbandingan luas irisan '
        'dan gabungannya (IoU) minimal 0,25, serta tidak terpotong tepi gambar. '
        'Dari '+str(s['reference_buildings'])+' bangunan pembanding, '
        +str(s['matched_buildings'])+' mendapat pasangan. Sebanyak 50 pasangan '
        'dipilih acak untuk pengujian.')
    add('3.1 Perhitungan RMSE dan CE90', 'subheading')
    add('RMSE merangkum besar selisih posisi; nilai kecil berarti posisi lebih '
        'dekat dengan pembanding. Rumus umum: <b>RMSE X = √(Σdx²/n); '
        'RMSE Y = √(Σdy²/n); RMSE 2D = √[Σ(dx² + dy²)/n]</b>. '
        'Σ berarti jumlah seluruh nilai; n adalah jumlah pasangan. '
        '2D menggabungkan arah X dan Y.')
    add('CE90 adalah perkiraan radius yang mencakup 90% kesalahan posisi. '
        'Rumus materi: <b>CE90 = 1,5175 × RMSE 2D</b>, dengan asumsi kesalahan '
        'bersebaran normal dan seimbang ke segala arah, tanpa bias.')
    add('Untuk setiap titik: dx = X hasil - X referensi; dy = Y hasil - Y referensi. '
        'Jumlah dx² = '+fmt(p['sum_dx2'])+' m²; jumlah dy² = '+fmt(p['sum_dy2'])+' m²; n = 50.')
    add('RMSE X = √('+fmt(p['sum_dx2'])+'/50) = '+fmt(p['rmse_x_m'])+' m.<br/>'
        'RMSE Y = √('+fmt(p['sum_dy2'])+'/50) = '+fmt(p['rmse_y_m'])+' m.<br/>'
        'RMSE 2D = √(('+fmt(p['sum_dx2'])+' + '+fmt(p['sum_dy2'])+')/50) '
        '= <b>'+fmt(p['rmse_2d_m'])+' m</b>.<br/>'
        'CE90 = 1,5175 × '+fmt(p['rmse_2d_m'], 6)+' = <b>'+fmt(p['ce90_m'])+' m</b>.')
    tab(['Ringkasan posisi', 'Hasil'], [
        ['Bias rata-rata X / Y', fmt(p['bias_x_m'])+' m / '+fmt(p['bias_y_m'])+' m'],
        ['Simpangan baku X / Y', fmt(p['sd_x_m'])+' m / '+fmt(p['sd_y_m'])+' m'],
        ['Persentil 90% error sampel', fmt(p['p90_empiris_m'])+' m'],
        ['Error terbesar dalam sampel', fmt(p['maximum_m'])+' m'],
    ], [.65, .35])
    add('3.2 Arti hasil posisi', 'subheading')
    add('Bias adalah rata-rata selisih posisi; simpangan baku menunjukkan '
        'penyebarannya. Sebanyak 90% sampel memiliki selisih paling besar '
        +fmt(p['p90_empiris_m'])+' m. RMSE 2D belum memenuhi contoh toleransi '
        'skala 1:2.500, yaitu 0,0005 × 2.500 = 1,25 m. '
        'Hasil ini mengukur kecocokan terhadap penanda pada gambar, '
        'bukan ketelitian GPS atau pengukuran lapangan.')
    add('Moran I dipakai untuk memeriksa apakah kesalahan besar berkumpul '
        'di suatu lokasi. Pemeriksaan memakai empat titik '
        'terdekat yang saling dihubungkan. Moran I = '+fmt(p['moran_i_radial'],4)+
        '; p dari 999 pengacakan = '+fmt(p['moran_p_permutation'],3)+'. '+
        ('Pada batas 0,05, sampel menunjukkan pengelompokan error yang perlu ditinjau.'
         if p['moran_p_permutation']<.05 else
         'Pada batas 0,05, belum ada bukti kuat bahwa kesalahan mengelompok. '
         'Ini tidak berarti semua kesalahan pasti acak.'))

    add('', 'pagebreak')
    add('4. Kelengkapan Atribut dan Topologi', 'heading')
    audit = s['quality_audit']
    add('Atribut berarti keterangan objek, misalnya ID, jenis, luas, dan koordinat. '
        '<b>Kelengkapan = isian wajib terisi / seluruh isian wajib × 100%</b>. '
        'Nilai kosong dan angka tidak berhingga dianggap tidak terisi. '
        'Targetnya 100%. Kelengkapan ini tidak berarti seluruh objek kota sudah terpetakan.')
    grouped = {}
    for row in audit['completeness']:
        g = grouped.setdefault(row['dataset'], [row['total'], 0, 0])
        g[1] += row['filled']; g[2] += row['total']
    tab(['Data', 'Objek', 'Isian terisi / wajib', 'Rasio'],
        [[name, g[0], str(g[1])+' / '+str(g[2]), pct(g[1]/g[2])] for name,g in grouped.items()],
        [.31,.14,.33,.22])
    add('4.1 Pemeriksaan poligon', 'subheading')
    totals = {}
    for name in ['Referensi', 'Hasil model']:
        rows = [r for r in audit['topology'] if r['dataset']==name]
        totals[name] = {key:sum(r[key] for r in rows) for key in [
            'polygons','invalid_after_repair','overlap_count','gap_count','gap_m2',
            'excluded_sliver_candidates','retained_sliver_candidates','duplicate_ids','domain_m2','coverage_m2']}
    tab(['Pemeriksaan', 'Referensi', 'Hasil model'], [
        ['Poligon diperiksa']+[totals[n]['polygons'] for n in totals],
        ['Geometri tidak valid']+[totals[n]['invalid_after_repair'] for n in totals],
        ['ID berulang']+[totals[n]['duplicate_ids'] for n in totals],
        ['Overlap di atas 0,01 m²']+[totals[n]['overlap_count'] for n in totals],
        ['Jumlah gap']+[totals[n]['gap_count'] for n in totals],
        ['Luas gap (m²)']+[fmt(totals[n]['gap_m2']) for n in totals],
        ['Kandidat sliver dikeluarkan']+[totals[n]['excluded_sliver_candidates'] for n in totals],
        ['Kandidat sliver tersisa']+[totals[n]['retained_sliver_candidates'] for n in totals],
    ], [.5,.25,.25])
    add('Topologi adalah susunan hubungan batas area pada peta. Overlap berarti '
        'dua area saling menumpuk. Gap berarti celah kosong: area berlabel yang tidak lagi tertutup poligon setelah komponen '
        'kecil disaring. Kandidat sliver ditetapkan sebagai komponen raster di bawah '
        '4 m²; objek kecil tersebut belum tentu salah. Satu area dapat tercatat '
        'sebagai gap dan kandidat sliver, sehingga jumlahnya tidak dijumlahkan. '
        'Area tanpa label tidak dimasukkan. Fragmen paling luas 0,01 m² diabaikan '
        'sebagai toleransi hitungan geometri.')
    add('Target overlap, gap, geometri tidak valid, dan ID berulang adalah nol. '
        'Gap akibat penyaringan perlu diperbaiki pada produk poligon akhir, misalnya '
        'dengan mempertahankan komponen kecil atau menggabungkannya ke tetangga '
        'yang sesuai setelah diperiksa. Pengujian ini tidak mengubah sampel '
        'klasifikasi dan posisi yang telah dihitung.')

    add('', 'pagebreak')
    add('5. Evaluasi dan Perbaikan', 'heading')
    tab(['Aspek kualitas', 'Temuan dan tindakan'], [
        ['Akurasi', 'OA 73%, Kappa 0,5909, RMSE 2D 4,98 m, dan CE90 7,55 m. Model perlu diperbaiki.'],
        ['Presisi', 'Sebaran residual X dan Y masih beberapa meter. Pengukuran GPS berulang tidak dilakukan.'],
        ['Kelengkapan', 'Rasio isian wajib '+pct(audit['attribute_completeness'])+'. Cakupan objek kota tidak dinilai; posisi hanya pada pasangan yang lolos pencocokan.'],
        ['Konsistensi', 'Kelas dan CRS seragam. Jumlah gap serta overlap diperiksa pada seluruh poligon asli; lihat bagian 4.'],
        ['Validitas', 'Nilai kelas dan struktur poligon diperiksa. Poligon di bawah 4 m² tidak menjadi sampel agar fragmen kecil tidak mendominasi.'],
        ['Ketepatan waktu', 'Dataset historis, bukan kondisi Palu saat ini. Cocok untuk evaluasi metode pemetaan.'],
        ['Keunikan', 'ID sampel tidak berulang dan pasangan posisi satu-ke-satu.'],
    ], [.28, .72])
    add('Perbaikan utama adalah membedakan lahan lainnya dari vegetasi dengan '
        'menambah variasi data latihan dan ciri citra yang sesuai. Bentuk bangunan '
        'yang menyatu atau terpecah juga perlu diperbaiki. Setelah perbaikan model, '
        'uji kembali pada data uji baru agar penilaian tidak mengikuti data yang sudah dilihat.')
    add('6. Kesimpulan', 'heading')
    add('Seluruh metrik yang diminta telah dihitung dari data nyata: OA, PA, UA, '
        'Kappa, RMSE, dan CE90. Model dasar belum mencapai target kualitas. '
        'Kesalahan klasifikasi terbesar terjadi pada lahan lainnya, sedangkan '
        'batas bangunan yang kurang tepat memengaruhi posisi titik pusatnya. '
        'Temuan ini menjadi dasar perbaikan, bukan alasan untuk mengubah nilai hasil uji.')
    add('Sumber dan Bukti Perhitungan', 'subheading')
    add('OpenEarthMap, Xia dkk. (2023), DOI: 10.1109/WACV56688.2023.00619; '
        'rilis data: zenodo.org/records/7223446. Atribusi citra Palu: xBD/Maxar, '
        'lisensi CC BY-NC-SA 4.0. Citra RGB: salinan ISP Universitat de Valencia '
        'di Hugging Face, openearthmap-taco.')
    add('Label manual: https://zenodo.org/records/7223446<br/>'
        'Gambar RGB: https://huggingface.co/datasets/isp-uv-es/openearthmap-taco<br/>'
        'Website: https://elainekeishamp.github.io/peta-taman-medan/')
    add('Bukti lengkap tersedia pada uji-klasifikasi.csv (100 baris), '
        'uji-posisi.csv (50 baris), kelengkapan-atribut.csv, audit-topologi.csv, '
        'temuan-topologi.geojson, data-palu.zip, dan analisis.py. '
        'Website menampilkan citra, label referensi, hasil model, poligon salah '
        'klasifikasi, dan garis selisih posisi agar setiap hasil dapat ditelusuri.')
    return flow


def make_reports(result, output):
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Table, TableStyle, Spacer, PageBreak
    from reportlab.lib import colors
    from docx import Document
    from docx.shared import Pt, Inches, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from html.parser import HTMLParser

    font_dir = Path('C:/Windows/Fonts')
    for name, file in [('TNR','times.ttf'),('TNR-Bold','timesbd.ttf')]:
        pdfmetrics.registerFont(TTFont(name, str(font_dir/file)))
    pdfmetrics.registerFontFamily('TNR', normal='TNR', bold='TNR-Bold', italic='TNR', boldItalic='TNR-Bold')
    styles = {
        'body': ParagraphStyle('body', fontName='TNR', fontSize=12, leading=16, spaceAfter=5, alignment=TA_JUSTIFY),
        'title': ParagraphStyle('title', fontName='TNR-Bold', fontSize=14, leading=19, spaceAfter=12, alignment=TA_CENTER),
        'heading': ParagraphStyle('heading', fontName='TNR-Bold', fontSize=14, leading=19, spaceAfter=8, spaceBefore=9, keepWithNext=True),
        'subheading': ParagraphStyle('subheading', fontName='TNR-Bold', fontSize=13, leading=18, spaceAfter=6, spaceBefore=7, keepWithNext=True),
        'cell': ParagraphStyle('cell', fontName='TNR', fontSize=12, leading=15),
        'header': ParagraphStyle('header', fontName='TNR-Bold', fontSize=12, leading=15),
    }
    flow = report_flow(result); story = []; width = A4[0]-144
    document = Document(); section = document.sections[0]
    section.page_width=Pt(A4[0]); section.page_height=Pt(A4[1])
    section.left_margin=Pt(72); section.right_margin=Pt(72)
    section.top_margin=Pt(54); section.bottom_margin=Pt(54); section.footer_distance=Pt(22)
    for name in ['Normal','Title','Heading 1','Heading 2']:
        st=document.styles[name]; st.font.name='Times New Roman'; st.font.color.rgb=RGBColor(0,0,0)
        st.font.size=Pt(12 if name=='Normal' else 13 if name=='Heading 2' else 14)
        st.font.bold=name!='Normal'; st.paragraph_format.space_after=Pt(7)
        st.paragraph_format.line_spacing=Pt(17 if name=='Normal' else 19)
        st.element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'),'Times New Roman')
    for border in document.styles.element.xpath('.//w:pBdr'):
        border.getparent().remove(border)
    class Rich(HTMLParser):
        def __init__(self,p): super().__init__(); self.p=p; self.bold=False
        def handle_starttag(self,t,a):
            if t=='b': self.bold=True
            if t=='br': self.p.add_run().add_break()
        def handle_endtag(self,t):
            if t=='b': self.bold=False
        def handle_data(self,text):
            r=self.p.add_run(text); r.font.name='Times New Roman'; r.font.size=self.p.style.font.size
            if self.bold: r.bold=True
    def doc_para(text,kind):
        name={'title':'Title','heading':'Heading 1','subheading':'Heading 2'}.get(kind,'Normal')
        p=document.add_paragraph(style=name)
        p.alignment=WD_ALIGN_PARAGRAPH.CENTER if kind=='title' else WD_ALIGN_PARAGRAPH.JUSTIFY if kind=='body' and '<br' not in text else WD_ALIGN_PARAGRAPH.LEFT
        Rich(p).feed(text)
    for kind,payload in flow:
        if kind=='pagebreak':
            story.append(PageBreak()); document.add_page_break()
        elif kind=='table':
            headers,rows,fractions=payload
            cells=[[Paragraph(str(x),styles['header']) for x in headers]]+[[Paragraph(str(x),styles['cell']) for x in row] for row in rows]
            t=Table(cells,colWidths=[width*f for f in fractions],repeatRows=1)
            t.setStyle(TableStyle([('VALIGN',(0,0),(-1,-1),'TOP'),('LINEABOVE',(0,0),(-1,0),.5,colors.black),
                       ('LINEBELOW',(0,0),(-1,0),.5,colors.black),('LINEBELOW',(0,-1),(-1,-1),.5,colors.black),
                       ('LEFTPADDING',(0,0),(-1,-1),5),('RIGHTPADDING',(0,0),(-1,-1),5),
                       ('TOPPADDING',(0,0),(-1,-1),5),('BOTTOMPADDING',(0,0),(-1,-1),5)]))
            story.extend([t,Spacer(1,9)])
            table=document.add_table(rows=1,cols=len(headers)); table.autofit=False
            for i,fraction in enumerate(fractions): table.columns[i].width=Pt(width*fraction)
            for row_index,values in enumerate([headers]+rows):
                row=table.rows[0] if row_index==0 else table.add_row()
                for col_index,value in enumerate(values):
                    cell=row.cells[col_index]; cell.width=Pt(width*fractions[col_index]);cell.vertical_alignment=WD_CELL_VERTICAL_ALIGNMENT.CENTER
                    p=cell.paragraphs[0];p.paragraph_format.line_spacing=Pt(15);p.paragraph_format.space_after=Pt(0)
                    p.paragraph_format.space_before=Pt(0)
                    r=p.add_run(str(value));r.font.name='Times New Roman';r.font.size=Pt(12);r.bold=row_index==0
                    pr=cell._tc.get_or_add_tcPr(); margins=OxmlElement('w:tcMar')
                    for side in ['top','left','bottom','right']:
                        edge=OxmlElement('w:'+side);edge.set(qn('w:w'),'100');edge.set(qn('w:type'),'dxa');margins.append(edge)
                    pr.append(margins)
                    borders=OxmlElement('w:tcBorders')
                    for edge_name in ['top','bottom','left','right']:
                        edge=OxmlElement('w:'+edge_name);edge.set(qn('w:val'),'single' if (edge_name=='top' and row_index==0) or (edge_name=='bottom' and row_index in [0,len(rows)]) else 'nil');edge.set(qn('w:sz'),'4');edge.set(qn('w:color'),'000000');borders.append(edge)
                    pr.append(borders)
                trpr=row._tr.get_or_add_trPr();trpr.append(OxmlElement('w:cantSplit'))
                if row_index==0:trpr.append(OxmlElement('w:tblHeader'))
            blank=document.add_paragraph();blank.paragraph_format.space_after=Pt(0);blank.paragraph_format.line_spacing=Pt(7)
        else:
            story.append(Paragraph(payload,styles[kind]));doc_para(payload,kind)
    def page_number(canvas,doc):
        canvas.setFont('TNR',12);canvas.drawCentredString(A4[0]/2,28,str(doc.page))
    SimpleDocTemplate(str(output/'laporan-evaluasi.pdf'),pagesize=A4,leftMargin=72,rightMargin=72,
                      topMargin=54,bottomMargin=54,title='Ketepatan Peta Bangunan, Vegetasi, dan Lahan Lainnya di Kota Palu',
                      author='ElaineKeishamp').build(story,onFirstPage=page_number,onLaterPages=page_number)
    footer=section.footer.paragraphs[0];footer.alignment=WD_ALIGN_PARAGRAPH.CENTER
    field=OxmlElement('w:fldSimple');field.set(qn('w:instr'),'PAGE')
    r=OxmlElement('w:r');pr=OxmlElement('w:rPr');fonts=OxmlElement('w:rFonts')
    fonts.set(qn('w:ascii'),'Times New Roman');fonts.set(qn('w:hAnsi'),'Times New Roman')
    pr.append(fonts);size=OxmlElement('w:sz');size.set(qn('w:val'),'24');pr.append(size);r.append(pr)
    text=OxmlElement('w:t');text.text='1';r.append(text);field.append(r);footer._p.append(field)
    document.core_properties.title='Ketepatan Peta Bangunan, Vegetasi, dan Lahan Lainnya di Kota Palu'
    document.core_properties.author='ElaineKeishamp'
    document.save(output/'laporan-evaluasi-lengkap.docx')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, default=ROOT)
    parser.add_argument('--report-only', action='store_true')
    args = parser.parse_args()
    if args.report_only:
        result = json.loads((args.output/'hasil-palu.js').read_text(encoding='utf-8').removeprefix('window.PALU_DATA = ').strip().removesuffix(';'))
    else:
        result = evaluate(args.output)
    make_reports(result, args.output)
