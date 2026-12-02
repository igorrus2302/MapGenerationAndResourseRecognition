"""Local interactive workspace. Observations are generated only on an explicit POST."""

from __future__ import annotations

import secrets
import shutil
import threading
import webbrowser
import json
import math
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Callable
from urllib.parse import urlsplit, parse_qs

from .viewer import build_viewer, _manual_observation_bundle
from ..observations.observations import PRELIMINARY_TABLES, TABLE_FIELDS, save_preliminary_observations, save_observations
from ..observations.surface_grid import surface_grid_public, surface_reading_page
from ..data_exchange.server_import import import_observation_file
from ..data_exchange.observation_documents import MAX_DOCUMENT_BYTES
from ..recognition.recognition import save_recognition


def expedition_input(data: dict, config: dict, preliminary: dict | None, payload: dict | None) -> dict:
    """Keep collected measurements intact and validate any manually added records."""
    original = {name: preliminary["tables"].get(name, []) if preliminary is not None else []
                for name in PRELIMINARY_TABLES}
    if payload is None:
        if preliminary is None:
            raise ValueError("Сначала соберите предварительные наблюдения")
        return {name: original[name] for name in PRELIMINARY_TABLES}
    if isinstance(payload, dict) and "surface_contacts" not in payload and not original.get("surface_contacts"):
        payload = {**payload, "surface_contacts": []}
    if not isinstance(payload, dict) or set(payload) != set(PRELIMINARY_TABLES):
        raise ValueError("Некорректный набор предварительных таблиц")
    if preliminary is None and not any(payload.values()):
        raise ValueError("Сначала соберите или загрузите предварительные наблюдения")
    rocks = {rock["id"]: rock["name"] for rock in data["rocks"]}
    dims = data["dimensions"]
    numeric = set("x_m y_m surface_elevation_m magnetic_anomaly_nt magnetic_sigma_nt gamma_count_rate_cps gamma_sigma_cps position_uncertainty_m elevation_uncertainty_m slope_deg local_relief_m".split())
    signed = {"x_m", "y_m", "surface_elevation_m", "magnetic_anomaly_nt", "local_relief_m"}
    contact_coordinates = set("start_x_m start_y_m end_x_m end_y_m start_elevation_m end_elevation_m".split())
    angles = {"strike_deg", "dip_deg", "dip_direction_deg"}
    numeric.update(contact_coordinates | angles | {"trace_azimuth_deg"})
    signed.update(contact_coordinates)
    for name, rows in payload.items():
        if not isinstance(rows, list) or len(rows) > 100000:
            raise ValueError(f"Некорректный размер таблицы {name}")
        existing = {row["observation_id"]: row for row in original[name]}
        seen = set()
        for row in rows:
            if not isinstance(row, dict) or set(row) != set(TABLE_FIELDS[name]):
                raise ValueError(f"Неверные поля таблицы {name}")
            identifier = row["observation_id"]
            if not isinstance(identifier, str) or not identifier.strip() or identifier in seen:
                raise ValueError(f"Повторяющийся или пустой идентификатор: {name}")
            seen.add(identifier)
            if identifier in existing:
                if row != existing[identifier]:
                    raise ValueError(f"Собранное наблюдение изменено: {identifier}")
                continue
            if row["campaign_id"] != config["campaign_id"]:
                raise ValueError("Наблюдение относится к другой экспедиции")
            for key, value in row.items():
                if value is None and key in ({"slope_deg", "local_relief_m"} | angles):
                    continue
                if key in numeric:
                    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value == -999 or (key not in signed and value < 0):
                        raise ValueError(f"Некорректное значение {key}")
                elif not isinstance(value, str) or not value.strip():
                    raise ValueError(f"Не заполнено поле {key}")
            date.fromisoformat(row["survey_date"])
            tolerance = row.get("position_uncertainty_m", 0)
            if not (-tolerance <= row["x_m"] <= dims["width_m"] + tolerance and -tolerance <= row["y_m"] <= dims["height_m"] + tolerance):
                raise ValueError("Точка за пределами участка")
            if name == "outcrop_observations" and rocks.get(row["observed_rock_id"]) != row["observed_rock_name"]:
                raise ValueError("Неизвестная порода в наблюдении обнажения")
            if name == "surface_contacts":
                endpoints = [(row[f"{end}_x_m"], row[f"{end}_y_m"]) for end in ("start", "end")]
                valid_endpoints = all(-tolerance <= x <= dims["width_m"] + tolerance and
                                      -tolerance <= y <= dims["height_m"] + tolerance for x, y in endpoints)
                midpoint = [(a + b) / 2 for a, b in zip(*endpoints)]
                orientation = (row["strike_deg"], row["dip_deg"], row["dip_direction_deg"])
                valid_orientation = (all(a is None for a in orientation) or
                                     all(a is not None for a in orientation) and
                                     orientation[0] < 360 and orientation[1] <= 90 and orientation[2] < 360)
                if (not valid_endpoints or endpoints[0] == endpoints[1] or
                        math.dist((row["x_m"], row["y_m"]), midpoint) > 1e-6 or
                        row["trace_azimuth_deg"] >= 180 or not valid_orientation or
                        row["rock_a_id"] == row["rock_b_id"] or
                        not all(row[key] in rocks for key in ("rock_a_id", "rock_b_id"))):
                    raise ValueError("Некорректная геометрия или породы поверхностного контакта")
            if name == "terrain_observations" and (row["terrain_type"] not in {"hill", "depression", "slope", "flat", "undetermined"} or
                    (row["slope_deg"] is not None and row["slope_deg"] > 90)):
                raise ValueError("Некорректные характеристики рельефа")
        if not existing.keys() <= seen:
            raise ValueError("Отсутствуют ранее собранные наблюдения")
    return payload


def _persist_import(bundle: dict, output_directory: Path, expedition_collected: bool) -> None:
    """Prepare all exported observations before atomically replacing the active folder."""
    destination=output_directory/'observations'
    output_directory.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(prefix='.observation-import-',dir=output_directory) as tmp:
        staging=Path(tmp)/'new'
        backup=Path(tmp)/'old'
        saver=save_observations if expedition_collected else save_preliminary_observations
        saver(bundle, staging)
        # Generated reports remain snapshots of the original expedition.
        if (destination/'documents').is_dir():
            shutil.copytree(destination/'documents',staging/'documents')
        if destination.exists():destination.rename(backup)
        try:
            staging.rename(destination)
        except Exception:
            if backup.exists():backup.rename(destination)
            raise


def serve_workspace(data: dict[str, Any], observation_config: dict[str, Any],
                    observation_seed: int, collect_preliminary: Callable[[], dict],
                    collect_expedition: Callable[[dict], dict],
                    recognize_observations: Callable[[dict], dict], *,
                    port: int = 0, open_browser: bool = True,
                    output_directory: Path | None = None, mineral_catalog: dict | None = None) -> None:
    """Serve explicit collection and recognition stages and authoritative file imports."""
    endpoint = "/collect/" + secrets.token_urlsafe(24)
    expedition_endpoint = "/expedition/" + secrets.token_urlsafe(24)
    recognition_endpoint = "/recognition/" + secrets.token_urlsafe(24)
    import_endpoint = "/import/" + secrets.token_urlsafe(24)
    surface_endpoint = "/surface-readings/" + secrets.token_urlsafe(24)
    with TemporaryDirectory(prefix="geo-workspace-") as directory:
        initial = build_viewer(
            data, Path(directory) / "initial.html",
            observation_config=observation_config, observation_seed=observation_seed,
            collect_endpoint=endpoint, expedition_endpoint=expedition_endpoint,
            recognition_endpoint=recognition_endpoint,
            import_endpoint=import_endpoint if output_directory is not None else None,
            expedition_collected=False,
        )
        current = initial
        preliminary = None
        active_bundle = _manual_observation_bundle(data,observation_config)
        expedition_collected = False
        recognition_collected = False
        lock = threading.Lock()
        rocks=[{key:r[key] for key in ('id','name','color')} for r in data['rocks']]

        def stage_view(bundle, *, expedition, recognition=None):
            return build_viewer(
                data, Path(directory)/('stage-'+secrets.token_hex(8)+'.html'),
                observations=bundle, recognition=recognition,
                preliminary_collected=True, expedition_collected=expedition,
                expedition_endpoint=None if expedition else expedition_endpoint,
                recognition_endpoint=recognition_endpoint,
                import_endpoint=import_endpoint if output_directory is not None else None,
                surface_endpoint=surface_endpoint,
                observation_seed=observation_seed, observation_config=observation_config,
                mineral_catalog=mineral_catalog)

        def persist_view(page):
            if output_directory is not None:
                dest=Path(output_directory)/'map_view.html'
                temporary=dest.with_suffix('.tmp')
                shutil.copyfile(page,temporary)
                temporary.replace(dest)

        def persist_bundle_metadata(bundle):
            if output_directory is not None:
                path_json=Path(output_directory)/'observations/observations.json'
                temp=path_json.with_suffix('.tmp')
                with temp.open("w", encoding="utf-8") as stream:
                    json.dump(bundle, stream, ensure_ascii=False, indent=2, allow_nan=False)
                temp.replace(path_json)

        class Handler(BaseHTTPRequestHandler):
            def send_bytes(self, status: int, content: bytes, content_type: str) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(content)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(content)

            def send_json(self,status,body):
                self.send_bytes(status,json.dumps(body,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode(),'application/json')

            def read_body(self,limit):
                try:size=int(self.headers.get('Content-Length','0'))
                except ValueError:raise ValueError('Некорректный размер файла')
                if not 0<=size<=limit:raise ValueError('Слишком большой пакет наблюдений')
                body=self.rfile.read(size)
                if len(body)!=size:raise ValueError('Неполный файл')
                return body

            def do_GET(self) -> None:
                url = urlsplit(self.path)
                path = url.path
                if path == surface_endpoint:
                    with lock:
                        grid = active_bundle.get("surface_grid")
                    params = parse_qs(url.query)
                    try:
                        table = params["table"][0]
                        start = int(params["start"][0])
                        count = int(params["count"][0])
                        if not grid or table not in grid["channels"] or not 0 <= start < grid["point_count"] or not 1 <= count <= 1000:
                            raise ValueError
                    except (KeyError, ValueError):
                        self.send_json(400, {"ok": False, "error": "Некорректная страница метровых наблюдений"})
                        return
                    self.send_json(200, surface_reading_page(grid, table, start, count))
                    return
                if path == "/observations/observations.json" and output_directory is not None:
                    with lock:
                        archive = Path(output_directory) / "observations/observations.json"
                        if not archive.is_file():
                            self.send_error(404)
                            return
                        stream = archive.open("rb")
                        size = archive.stat().st_size
                    with stream:
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(size))
                        self.send_header("Content-Disposition", 'attachment; filename="observations.json"')
                        self.end_headers()
                        shutil.copyfileobj(stream, self.wfile)
                    return
                if path != "/":
                    self.send_error(404)
                    return
                with lock:
                    stream = current.open("rb")
                    size = current.stat().st_size
                with stream:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(size))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    shutil.copyfileobj(stream, self.wfile)

            def do_POST(self) -> None:
                nonlocal current, preliminary, expedition_collected, recognition_collected, active_bundle
                parts=urlsplit(self.path)
                path=parts.path
                if path not in {endpoint, expedition_endpoint, recognition_endpoint, import_endpoint}:
                    self.send_error(404)
                    return
                with lock:
                    try:
                        if path == import_endpoint:
                            if output_directory is None:
                                raise ValueError('Серверный импорт недоступен')
                            params=parse_qs(parts.query,keep_blank_values=True)
                            one=lambda k,default='':params.get(k,[default])[0]
                            table=one('table');scope=one('scope')
                            if scope not in ('preliminary','field') or (scope=='field' and not expedition_collected):
                                raise ValueError('Полевые наблюдения доступны после запуска экспедиции')
                            if table not in TABLE_FIELDS:
                                raise ValueError('Неизвестная таблица наблюдений')
                            allowed=params.get('allowed',[])
                            eligible=set(PRELIMINARY_TABLES) if scope=='preliminary' else set(TABLE_FIELDS)
                            if not allowed or not set(allowed)<=eligible or table not in allowed:
                                raise ValueError('Файл не соответствует текущему разделу наблюдений')
                            body=self.read_body(MAX_DOCUMENT_BYTES)
                            merged,result=import_observation_file(surface_grid_public(active_bundle),one('filename'),body,selected_table=table,
                                allowed_tables=allowed,rock_reference=rocks,source_kind=one('source_kind'))
                            if result['added']:
                                if active_bundle.get('surface_grid'):
                                    merged['surface_grid'] = active_bundle['surface_grid']
                                if not expedition_collected:
                                    merged['stage']='preliminary'
                                else:
                                    merged['recognition_stale']=True
                                # Build the replacement page first; no recalculation after an import.
                                next_view=stage_view(merged,expedition=expedition_collected)
                                _persist_import(merged,Path(output_directory),expedition_collected)
                                active_bundle=merged
                                if not expedition_collected:preliminary=merged
                                recognition_collected=False
                                current=next_view
                                if expedition_collected:
                                    # Persist the same snapshot for opening offline, with old results hidden.
                                    try:
                                        persist_view(next_view)
                                    except OSError as error:
                                        print(f'Не удалось обновить автономный HTML: {error}',flush=True)
                            self.send_json(200,{'ok':True,'result':result,'bundle':surface_grid_public(active_bundle)})
                            return
                        if path == endpoint and preliminary is None and not expedition_collected:
                            result = collect_preliminary()
                            current = stage_view(result,expedition=False)
                            preliminary = active_bundle = result
                        elif path == expedition_endpoint and not expedition_collected:
                            body=self.read_body(64*1024*1024)
                            payload=json.loads(body) if body else None
                            if output_directory is not None:
                                # Only already validated server-side imports can enter expedition.
                                tables=expedition_input(data,observation_config,preliminary,None)
                                if payload is not None and payload!=tables:
                                    raise ValueError('Наблюдения на странице устарели; обновите страницу')
                            else:
                                tables=expedition_input(data,observation_config,preliminary,payload)
                            surface_grid = preliminary.get('surface_grid') if preliminary else None
                            final_bundle = (collect_expedition(tables, preliminary_grid=surface_grid)
                                            if surface_grid else collect_expedition(tables))
                            if active_bundle.get('import_log'):
                                final_bundle['import_log']=active_bundle['import_log']
                                persist_bundle_metadata(final_bundle)
                            next_view=stage_view(final_bundle,expedition=True)
                            persist_view(next_view)
                            active_bundle=final_bundle
                            current=next_view
                            expedition_collected=True
                        elif path == recognition_endpoint:
                            if not expedition_collected:
                                raise ValueError('Сначала запустите разведочную экспедицию на вкладке 03')
                            self.read_body(0)
                            if not recognition_collected:
                                # Only the canonical observations, including successful imports,
                                # are passed to the recognizer. Never regenerate the expedition.
                                bundle=dict(active_bundle)
                                bundle.pop('recognition_stale',None)
                                recognition=recognize_observations(bundle)
                                next_view=stage_view(bundle,expedition=True,recognition=recognition)
                                if output_directory is not None:
                                    output=Path(output_directory)
                                    save_recognition(recognition,output/'recognition.json')
                                    save_recognition(recognition['reconstructed_map'],output/'reconstructed_map.json')
                                    if active_bundle.get('recognition_stale'):
                                        persist_bundle_metadata(bundle)
                                    persist_view(next_view)
                                active_bundle=bundle
                                current=next_view
                                recognition_collected=True
                                print('Распознавание карты завершено. Результаты доступны на вкладках 04 и 05.',flush=True)
                    except (ValueError,KeyError,TypeError) as error:
                        self.send_json(400,{'ok':False,'error':str(error)})
                        return
                    except Exception as error:
                        print(f"Ошибка выполнения этапа: {error}", flush=True)
                        self.send_json(500,{'ok':False,'error':'Не удалось выполнить операцию. Проверьте сообщения в терминале.'})
                        return
                self.send_json(200,{'ok':True})

            def log_message(self, format: str, *args: Any) -> None:
                pass

        with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
            url = f"http://127.0.0.1:{server.server_port}/"
            print(f"Истинная карта готова. Просмотр: {url}", flush=True)
            print("Предварительные наблюдения ещё не собраны. Нажмите кнопку на вкладке 02.", flush=True)
            print("Для остановки нажмите Ctrl+C.", flush=True)
            if open_browser:
                webbrowser.open(url)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
