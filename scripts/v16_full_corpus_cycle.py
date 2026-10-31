"""V16 full-source orchestration run: detector -> independent text -> source dossiers.

Each Windows Scheduled Task execution is <= 53min. It never submits
formal HUMAN_CONFIRMED, only reads source PDFs and original machine/price
databases; writes isolated checkpoint and evidence under v16-*.
"""
from __future__ import annotations
import argparse,json,os,subprocess,sys,time,traceback,hashlib
from datetime import datetime,timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts.v16_corpus_acceptance import DATABASE,OUT,status,utc

STATE=OUT/"V16-AUTOMATED-CYCLE.json"
def save(stage,**kw):
    obj=dict(utc=utc(),stage=stage,**kw)
    temp=STATE.with_suffix(".tmp")
    temp.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding="utf8")
    temp.replace(STATE)
def eligible_gpu_python():
    gate=ROOT/"runtime/v16-gpu-validation.json"
    bench=ROOT/"runtime/v16-gpu-benchmark.json"
    if not gate.is_file() or not bench.is_file():
        return None
    try:
        d=json.loads(gate.read_text(encoding="utf8"))
        b=json.loads(bench.read_text(encoding="utf8"))
        digest=hashlib.sha256(bench.read_bytes()).hexdigest()
        exe=ROOT/"runtime/v16-gpu-venv/Scripts/python.exe"
        if not (d.get("enabled_for_next_scheduler_cycle") is True
                and d["benchmark_sha256"]==digest
                and d["gpu_device"]=="gpu:0"
                and d["isolated_full_V16_exact_parity"]==42
                and d["isolated_full_V16_original_image_regions"]==42
                and d["benchmark_exact_parity"]==48
                and b["device"]=="gpu:0" and b["parity_acceptance"] is True
                and exe.is_file()
                and str(exe.resolve()).casefold()==str(Path(d["python"]).resolve()).casefold()):
            raise ValueError("Validated GPU gate does not match current benchmark")
        return exe
    except Exception as error:
        print("V16_GPU_GATE_REJECTED_KEEP_CPU",type(error).__name__,str(error)[:180],flush=True)
        return None

def run_task(script,args,env,python_executable=None):
    executable=str(python_executable or sys.executable)
    cmd=[executable,"-u",str(ROOT/"scripts"/script),*map(str,args)]
    print("V16_START",script,*args,flush=True)
    completed=subprocess.run(cmd,cwd=ROOT,env=env,stdin=subprocess.DEVNULL,
        stdout=sys.stdout,stderr=subprocess.STDOUT,check=False)
    print("V16_FINISH",script,"EXIT",completed.returncode,flush=True)
    if completed.returncode:
        raise RuntimeError(f"{script} exited with code {completed.returncode}")
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--budget-minutes",type=float,default=53.)
    ap.add_argument("--detector-minutes",type=float,default=37.)
    ap.add_argument("--recognizer-minutes",type=float,default=13.)
    ap.add_argument("--max-pages",type=int,default=14265)
    cfg=ap.parse_args()
    if cfg.budget_minutes>54 or cfg.detector_minutes+cfg.recognizer_minutes>cfg.budget_minutes:
        raise ValueError("Safety time budget cannot exceed 54min hourly schedule")
    begin=time.monotonic()
    env=dict(os.environ,PYTHONPATH=str(ROOT/"runtime/v13-paddlex-3.7.2"),
             PYTHONUNBUFFERED="1")
    save("STARTING_CHECKPOINTED_V16_QA")
    try:
        if not DATABASE.exists():
            run_task("v16_corpus_acceptance.py",["init"],env)
        before=status()
        remaining=before["independent_detector_by_state"].get("PENDING",0)
        print("V16_CYCLE_START",json.dumps(before,ensure_ascii=False),flush=True)
        if remaining:
            save("INDEPENDENT_DETECTION",remaining_source_pages=remaining)
            run_task("v16_full_corpus_detector.py",
                ["--max-new-pages",cfg.max_pages,
                 "--max-minutes",cfg.detector_minutes],env)
        mid=status()
        # Stage 2 may proceed on finished independent detector pages even
        # if low-risk detection remains pending. Keeps both pipelines fed.
        available=mid["independent_detector_by_state"].get("DONE_V16",0)
        recognized=mid["independent_text_readback_by_state"].get("DONE_V16",0)
        texttodo=max(0,available-recognized-mid["independent_text_readback_by_state"].get("BLOCKED_TEXT_RECHECK",0))
        timeleft=cfg.budget_minutes*60-(time.monotonic()-begin)
        # Once all 14,265 source images have completed independent detection,
        # reclaim the 37-minute detector budget instead of wasting it every
        # hour. Keep four minutes for row screens, summary/clean exit, and
        # the 58-minute Windows Scheduler watchdog. No original data writes.
        detector_finished=mid["independent_detector_by_state"].get("PENDING",0)==0
        recognition_budget=(max(cfg.recognizer_minutes,cfg.budget_minutes-4.0)
                            if detector_finished else cfg.recognizer_minutes)
        if texttodo and timeleft>90:
            allowed=min(recognition_budget,timeleft/60-1.2)
            if allowed>0.5:
                gpu=eligible_gpu_python()
                selected_device="gpu:0" if gpu else "cpu"
                save("INDEPENDENT_TEXT_RECOGNITION",
                     text_source_pages_pending=texttodo,
                     selected_device=selected_device,
                     recognition_budget_minutes=round(allowed,2),
                     detector_already_complete=detector_finished)
                print("V16_SELECTED_OCR_DEVICE",selected_device,flush=True)
                try:
                    run_task("v16_independent_text_recognizer.py",
                        ["--device",selected_device,"--max-pages",cfg.max_pages,
                         "--max-minutes",allowed],env,python_executable=gpu)
                except Exception as gpu_error:
                    if not gpu:raise
                    # GPU failed after checkpoint; no rows are marked
                    # approved. Retry remaining pages with original CPU v6.
                    seconds=cfg.budget_minutes*60-(time.monotonic()-begin)
                    save("GPU_FAILED_FALLBACK_TO_CPU",error=str(gpu_error)[:240],
                         source_price_registry_untouched=True)
                    print("V16_GPU_RUNTIME_FAILED_SWITCHING_TO_CPU",
                          type(gpu_error).__name__,flush=True)
                    if seconds>120:
                        run_task("v16_independent_text_recognizer.py",
                            ["--device","cpu","--max-pages",cfg.max_pages,
                             "--max-minutes",max(.5,seconds/60-1.2)],env)
                    else:
                        raise RuntimeError("GPU failed with no time for CPU fallback; next hourly cycle will resume") from gpu_error
        timeleft=cfg.budget_minutes*60-(time.monotonic()-begin)
        if timeleft>42:
            # After the 14,265-page OCR pass is complete, the next bottleneck
            # is row-level numeric gap screening. The previous 1,500-page /
            # 2-minute cap throttled it to a few pages per hour. Give it up to
            # 42 minutes per scheduled cycle, retaining >=8 minutes for the
            # technical gate, arithmetic summary, checkpoint export and exit.
            screen_budget=min(42.0,max(.3,timeleft/60-8.0))
            print("V16_ROW_SCREEN_BUDGET_MINUTES",round(screen_budget,2),
                  "MAX_PAGES",cfg.max_pages,flush=True)
            run_task("v16_source_page_price_row_screen.py",
               ["--max-pages",cfg.max_pages,"--max-minutes",screen_budget],env)
        # Classify likely technical drawings/title sheets separately so an OCR
        # failure on a drawing is not automatically treated as a failed quote.
        # This is a conservative page-type hypothesis, never source truth.
        timeleft=cfg.budget_minutes*60-(time.monotonic()-begin)
        if timeleft>90:
            save("V16_PAGE_TYPE_TRIAGE")
            run_task("v16_page_type_triage.py",[],env)
        # Re-triage the row candidates after each checkpoint update. This is
        # isolated from the official price Registry and does not approve rows.
        timeleft=cfg.budget_minutes*60-(time.monotonic()-begin)
        if timeleft>60:
            save("V16_CANDIDATE_ROW_TRIAGE")
            run_task("v16_candidate_row_triage.py",[],env)
        # Independently reread numeric crops on the original rendered page
        # images with PP-OCRv6 on the validated GPU. It uses its own SQLite
        # checkpoint and lock; interruptions resume without touching OCR/V9.
        timeleft=cfg.budget_minutes*60-(time.monotonic()-begin)
        crop_python=eligible_gpu_python()
        if timeleft>120 and crop_python:
            crop_budget=min(35.0,max(.3,timeleft/60-8.0))
            if crop_budget>.3:
                save("V16_GPU_NUMERIC_CROP_OCR",
                     device="gpu:0",numeric_crop_budget_minutes=round(crop_budget,2))
                try:
                    run_task("v16_candidate_numeric_crop_ocr.py",
                        ["--max-minutes",crop_budget],env,python_executable=crop_python)
                except Exception as crop_error:
                    # The numeric-crop ledger is independent and checkpointed.
                    # Defer the remainder to the next hourly cycle.
                    print("V16_GPU_NUMERIC_CROP_OCR_RETRY_NEXT_CYCLE",
                          type(crop_error).__name__,str(crop_error)[:200],flush=True)
                    save("V16_GPU_NUMERIC_CROP_OCR_RETRY_NEXT_CYCLE",
                         error=type(crop_error).__name__,message=str(crop_error)[:240])
        # For the small set of numeric crop disagreements/low-confidence
        # values, run three alternate crop preprocessing variants on the same
        # validated GPU. Only start once every baseline numeric crop has a
        # checkpoint, otherwise the next cycle resumes the baseline first.
        timeleft=cfg.budget_minutes*60-(time.monotonic()-begin)
        crop_summary=OUT/"v16-row-candidate-triage"/"V16-NUMERIC-CROP-OCR-SUMMARY.json"
        if timeleft>90 and crop_python and crop_summary.is_file():
            try:
                crop_state=json.loads(crop_summary.read_text(encoding="utf8"))
                crop_complete=(crop_state.get("crop_statuses",{}).get("DONE",0)==
                               crop_state.get("unique_numeric_crops",-1))
            except Exception:crop_complete=False
            if crop_complete:
                variant_budget=min(8.0,max(.3,timeleft/60-5.0))
                if variant_budget>.3:
                    save("V16_GPU_NUMERIC_VARIANT_RECHECK",
                         device="gpu:0",variant_recheck_budget_minutes=round(variant_budget,2))
                    try:
                        run_task("v16_numeric_disagreement_recheck.py",
                            ["--max-minutes",variant_budget],env,python_executable=crop_python)
                    except Exception as variant_error:
                        print("V16_NUMERIC_VARIANT_RECHECK_RETRY_NEXT_CYCLE",
                              type(variant_error).__name__,str(variant_error)[:180],flush=True)
                        save("V16_NUMERIC_VARIANT_RECHECK_RETRY_NEXT_CYCLE",
                             error=type(variant_error).__name__,message=str(variant_error)[:220])
        # V17 is deliberately evidence-only. First align item names/units to
        # the source-image OCR row geometry, then link repeated exact numeric
        # fingerprints across PDFs without deduplicating source documents or
        # approving any price. It follows the V16 numeric readback checkpoint.
        timeleft=cfg.budget_minutes*60-(time.monotonic()-begin)
        if timeleft>90 and (
            OUT/"v16-row-candidate-triage"/
            "V16-UNRESOLVED-PRICE-ROW-REVIEW-QUEUE.csv").is_file():
            save("V17_SOURCE_ROW_CONTEXT_AND_PROVENANCE")
            run_task("v17_source_row_semantics.py",[],env)
            run_task("v17_group_source_candidate_fingerprints.py",[],env)
            # Offline, read-only whole-page review images; input fingerprints
            # make this idempotent, regenerating only changed page markup.
            timeleft=cfg.budget_minutes*60-(time.monotonic()-begin)
            if timeleft>180:
                save("V17_OFFLINE_ANNOTATED_SOURCE_PAGE_VIEWER")
                run_task("v17_generate_source_page_review_sheets.py",[],env)
        run_task("v16_source_technical_gate.py",[],env)
        if not (OUT/"V16-9976-MACHINE-DRAFT-ARITHMETIC-SUMMARY.json").is_file():
            run_task("v16_machine_row_field_arithmetic.py",[],env)
        run_task("v16_corpus_acceptance.py",["export"],env)
        current=status()
        machine_done=current["independent_detector_by_state"].get("DONE_REUSED_V14",0)+current["independent_detector_by_state"].get("DONE_V16",0)
        rec_done=current["independent_text_readback_by_state"].get("DONE_REUSED_V14",0)+current["independent_text_readback_by_state"].get("DONE_V16",0)
        if machine_done==14265 and rec_done==14265:
            stage="MACHINE_DOUBLE_OCR_COMPLETE_SOURCE_TRUTH_AND_PRICE_APPROVAL_STILL_PENDING"
        else:
            stage="RUNNING_FULL_CORPUS_QA_PARTIAL"
        save(stage,source_PDFs=1349,pages=14265,
             independently_detected_pages=machine_done,
             independently_recognized_pages=rec_done,
             remaining_detector=current["independent_detector_by_state"].get("PENDING",0),
             remaining_recognizer=current["independent_text_readback_by_state"].get("PENDING",0),
             source_price_truth_not_certified=True,
             business_price_publication_not_authorized=True,
             next_hourly_task_resumes_from_same_checkpoints=True)
        print("V16_CYCLE_COMPLETE",json.dumps(current,ensure_ascii=False),flush=True)
    except Exception as exc:
        save("CYCLE_FAILED_NEEDS_OPERATOR_ATTENTION",error=type(exc).__name__,
             message=str(exc)[:350],source_registry_untouched=True)
        raise
if __name__=="__main__":main()
