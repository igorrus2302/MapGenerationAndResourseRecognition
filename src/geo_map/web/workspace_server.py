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
from ..data_exchange.server_import import import_observation_file
from ..data_exchange.observation_documents import MAX_DOCUMENT_BYTES
from ..recognition.recognition import save_recognition


def expedition_input(data: dict, config: dict, preliminary: dict | None, payload: dict | None) -> dict:
    """Keep collected measurements intact and validate any manually added records."""
    original = preliminary["tables"] if preliminary is not None else {name: [] for name in PRELIMINARY_TABLES}
    if payload is None:
        if preliminary is None:
            raise ValueError("Сначала соберите предварительные наблюдения")
        return {name: original[name] for name in PRELIMINARY_TABLES}
    if not isinstance(payload, dict) or set(payload) != set(PRELIMINARY_TABLES):
        raise ValueError("Некорректный набор предварительных таблиц")
    if preliminary is None and not any(payload.values()):
        raise ValueError("Сначала соберите или загрузите предварительные наблюдения")
    rocks = {rock["id"]: rock["name"] for rock in data["rocks"]}
    dims = data["dimensions"]
    numeric = set("x_m y_m surface_elevation_m magnetic_anomaly_nt magnetic_sigma_nt gamma_count_rate_cps gamma_sigma_cps position_uncertainty_m elevation_uncertainty_m slope_deg local_relief_m".split())
    signed = {"x_m", "y_m", "surface_elevation_m", "magnetic_anomaly_nt", "local_relief_m"}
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
                if value is None and key in {"slope_deg", "local_relief_m"}:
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
                temp.write_text(json.dumps(bundle,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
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
                if urlsplit(self.path).path != "/":
                    self.send_error(404)
                    return
                with lock:
                    html = current.read_bytes()
                self.send_bytes(200, html, "text/html; charset=utf-8")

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
                            merged,result=import_observation_file(active_bundle,one('filename'),body,selected_table=table,
                                allowed_tables=allowed,rock_reference=rocks,source_kind=one('source_kind'))
                            if result['added']:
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
                            self.send_json(200,{'ok':True,'result':result,'bundle':active_bundle})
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
                            final_bundle = collect_expedition(tables)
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
