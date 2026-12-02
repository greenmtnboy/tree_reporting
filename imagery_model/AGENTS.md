# AGENTS.md (imagery model)

Working rules for the tree-detection model, its curator and its GPU fine-tunes.
`README.md` holds the mechanics and the policies' full text; `reports/` holds
each run's results. This file is the standing state and the decisions an agent
must not undo. Per-run session notes (instance ids, PIDs, timers) do not belong
here: put them in the run's report or its artifacts receipt.

## Current state (2026-11-20)

- **Next-training parent:** `sf-boston-nyc-fairfax-naip-swin-30cm-v22-curated-finetune`,
  `000-0000573.ckpt`, SHA256 `e5f458e808f8cd45c20f615b5527e7ee107f4f7eab01f37cef2ff7585d49fa57`.
  Results: `reports/four-city-v22-curated-finetune-results.md`. Lineage only: the
  live curator's model and confidence defaults are a separate decision.
- **Loss policy:** `configs/fine_tune_loss_policy.json` (`confirmed-background-double-v3`):
  genus 0.5, species 0.5, explicit single-tree 1.0, center 1.0, DBH 0.5, crown 1.0,
  and `confirmed_background_loss_weight = 2.0` on explicit confirmed-background pixels
  only (positive support, single-tree regions and vegetation groups exempt). Set it
  explicitly in every new frozen config; the schema fallback of 1.0 exists only so
  historical configs keep their meaning.
- **Recipe:** Swin Tiny, RGBN, 512 px at 30 cm, batch 2 × accumulation 16, bf16,
  LR 3e-5, weights-only warm start with a fresh optimizer, `fixed_pair_v1`
  augmentation, `source_passes_v1` budget (80-pass ceiling), patience 12 checks.
  Small is the fallback if Tiny saturates (`reports/tiny-vs-small-imagenet-capacity-v1-results.md`).
- **Open follow-up** (shared artifacts, `benchmarks/species-pair-followup-20261120/handoff.md`):
  the pear/*Gleditsia triacanthos* (32/32) and *Acer platanoides*/*Tilia cordata*
  (20/20) species-pair queues are complete and retired; *Magnolia grandiflora*/*Pittosporum
  undulatum* and *Quercus palustris*/*Gleditsia triacanthos* (0/15 each) remain. Before the next launch, confirm the completed tiles' published
  annotations are in the frozen inputs. After it, score against freshly paired v22
  predictions on identical labels and masks, and report both directions of each
  species confusion.

## Standing decisions

- **Parent-baseline gate** (`parent_baseline_v1`): evaluate the parent at step zero on
  the same frozen validation pixels, masks and objective as the candidate. Only a
  strictly lower `validation/loss` selects a trained checkpoint, and the parent
  advances only when the run completed, was verified, and
  `checkpoint_selection.eligible_for_parent_advance` is true. Never compare losses
  across objectives or validation subsets.
- **Validation is "Mark more done" only** (`more_done_validation_v1`, README
  "Curated validation policy"). Ordinary Done does not count; chip membership comes
  from the materialized manifest. Training admits any published curation with
  trusted supervision.
- **NYC trains on curated chips only.** Never fall back to the raw inventory. The
  sealed test set is never used for tuning.
- **Freeze once.** Published curation is frozen before allocation and not refrozen
  mid-run. Historical runs, configs and reports are immutable.
- **Report regressions.** Lower aggregate loss is not a per-city gain: report F1/F2,
  species and false-positive changes per city, and withhold intervals where a city
  has too few geographic blocks. Boston imagery years share ground; never pool them
  as independent locations.

## GPU runs

Each run needs the user's explicit authorization, and that authorization covers one
run: no retries, extensions, extra instances or live promotion without asking again.
The usual budget is one A10 with a four-hour absolute lifetime from allocation that
includes preparation, evaluation and collection (optimization cut off one hour
before, supervisor thirty minutes before). Within a run:

- Never duplicate a preparation, deployment or collector: check for the live one first.
- Verify the exact instance by API before any SSH, and run one collector per instance.
- Finish with archive SHA and download acknowledgement, every inference cohort, then
  the exact instance's termination verified by API.
- Score on the locked Linux CPU image from the run's archived source, write the
  report to `reports/`, and only then advance the parent record.
- Do not create monitoring automation; follow the run in the current task.

## Curator

Start and check it with `curator.py` (README, "Starting the local curator"). It
reuses a healthy instance and never replaces a running one. Never restart a curator
with unsaved edits, publish curation, or switch its model without the user's say-so.
Never read or print `.env` secrets; use the credential launcher.
