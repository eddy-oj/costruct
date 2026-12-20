#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml
from openpyxl import load_workbook
from sqlalchemy import delete, select

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.database import SessionLocal  # noqa: E402
from app.entitlements import ensure_personal_organization  # noqa: E402
from app.model_objects import create_model_object  # noqa: E402
from app.models import (  # noqa: E402
    Board,
    ModelObject,
    Project,
    Task,
    TaskAssignment,
    Timeline,
    TimelineDependency,
    TimelineLane,
    TimelineTask,
    User,
)
from app.project_users import ensure_named_project_user  # noqa: E402
from app.security import hash_password  # noqa: E402


TARGET_KEYS = {
    "outline": "outline", "activity": "activity", "start": "start", "finish": "finish",
    "status": "status", "lane": "lane", "dependencies": "dependencies",
    "milestone": "milestone", "priority": "priority", "duration": "duration",
}


def normalized(value: Any) -> str:
    return " ".join(str(value or "").strip().split())


def canonical_target(value: str) -> str:
    key = re.sub(r"[^a-z]+", "", value.casefold())
    if key not in TARGET_KEYS:
        raise ValueError(f"Unsupported Costruct target column: {value}")
    return TARGET_KEYS[key]


def parse_date(value: Any, formats: list[str]) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = normalized(value)
    if not text:
        return None
    for pattern in formats:
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            continue
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def nearest_parent_outline(outline: str, known: dict[str, Any]) -> str | None:
    parts = outline.split(".")
    for size in range(len(parts) - 1, 0, -1):
        candidate = ".".join(parts[:size])
        if candidate in known:
            return candidate
    return None


def read_rows(workbook_path: Path, config: dict[str, Any]) -> list[dict[str, Any]]:
    workbook = load_workbook(workbook_path, data_only=True, read_only=True)
    source_mapping = {normalized(source).casefold(): canonical_target(target) for source, target in config["column_mapping"].items()}
    assignment_mapping = {normalized(source).casefold(): responsibility for source, responsibility in config["assignment_columns"].items()}
    result: list[dict[str, Any]] = []
    for worksheet in workbook.worksheets:
        values = worksheet.iter_rows(values_only=True)
        headers = [normalized(value) for value in next(values, ())]
        if not headers or "activity" not in {source_mapping.get(header.casefold()) for header in headers}:
            continue
        for row_number, cells in enumerate(values, start=2):
            source = {headers[index]: cells[index] if index < len(cells) else None for index in range(len(headers)) if headers[index]}
            mapped: dict[str, Any] = {}
            assignments: list[tuple[str, str]] = []
            metadata: dict[str, Any] = {}
            for header, value in source.items():
                header_key = header.casefold()
                if header_key in assignment_mapping:
                    assignments.append((assignment_mapping[header_key], normalized(value)))
                elif header_key in source_mapping:
                    key = source_mapping[header_key]
                    if value not in (None, "") or key not in mapped:
                        mapped[key] = value
                elif value not in (None, ""):
                    metadata[header] = value.isoformat() if isinstance(value, (date, datetime)) else value
            if not normalized(mapped.get("activity")):
                continue
            result.append({
                "sheet": worksheet.title, "row_number": row_number, "mapped": mapped,
                "assignment_sources": assignments, "metadata": metadata,
            })
    return result


async def import_workbook(args: argparse.Namespace) -> dict[str, Any]:
    config = yaml.safe_load(args.config.read_text())
    raw_rows = read_rows(args.workbook, config)
    if not raw_rows:
        raise RuntimeError("No importable activity rows were found in the workbook.")

    formats = list(config.get("date_formats") or ["%Y-%m-%d"])
    status_mapping = {normalized(key).casefold(): value for key, value in config.get("status_mapping", {}).items()}
    progress_defaults = config.get("status_progress_defaults", {})
    split_pattern = re.compile(config.get("assignment_split_pattern", r"[,/;]+"))
    ignored_people = {normalized(value).casefold() for value in config.get("ignored_assignment_values", [])}
    rows_by_sheet: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in raw_rows:
        rows_by_sheet[row["sheet"]].append(row)

    async with SessionLocal() as session:
        owner = await session.scalar(select(User).where(User.email == args.owner_email.casefold()))
        if not owner:
            owner = User(
                email=args.owner_email.casefold(), display_name="Import Demo Owner",
                password_hash=hash_password(args.owner_password), is_active=True,
            )
            session.add(owner)
            await session.flush()

        project = await session.scalar(select(Project).where(Project.name == args.project_name, Project.deleted_at.is_(None)))
        if project and args.replace_project:
            await session.delete(project)
            await session.commit()
            project = None
        if not project:
            organization, _membership = await ensure_personal_organization(session, owner)
            project = Project(
                name=args.project_name,
                description=f"Imported from {args.workbook.name}",
                owner_id=owner.id,
                organization_id=organization.id,
            )
            session.add(project)
            await session.flush()
        board = await session.scalar(select(Board).where(Board.project_id == project.id, Board.deleted_at.is_(None)))
        if not board:
            board = Board(project_id=project.id, name=args.board_name, camera={}, layers=[])
            session.add(board)
            await session.flush()

        summary: dict[str, Any] = {
            "project_id": str(project.id), "project_name": project.name, "board_id": str(board.id),
            "timelines": [], "created_project_users": [], "warnings": [],
        }

        for sheet_name, sheet_rows in rows_by_sheet.items():
            timeline_name = config.get("timeline_name_template", "{sheet_name}").format(sheet_name=sheet_name)
            existing = await session.scalar(select(Timeline).where(
                Timeline.project_id == project.id, Timeline.name == timeline_name, Timeline.deleted_at.is_(None),
            ))
            if existing:
                if not args.replace_timelines:
                    raise RuntimeError(f"Timeline '{timeline_name}' already exists; use --replace-timelines to recreate it.")
                task_object_ids = list(await session.scalars(
                    select(Task.model_object_id)
                    .join(TimelineTask, TimelineTask.task_id == Task.id)
                    .where(TimelineTask.timeline_id == existing.id)
                ))
                await session.execute(delete(ModelObject).where(
                    ModelObject.id.in_([existing.model_object_id, *task_object_ids])
                ))
                await session.flush()

            parsed_dates = [parsed for row in sheet_rows for field in ("start", "finish") if (parsed := parse_date(row["mapped"].get(field), formats))]
            fallback_date = min(parsed_dates) if parsed_dates else date.today()
            timeline_object = await create_model_object(session, project_id=project.id, object_type="timeline", name=timeline_name)
            timeline = Timeline(
                model_object_id=timeline_object.id, project_id=project.id, name=timeline_object.name,
                range_start=fallback_date, range_end=max(parsed_dates) if parsed_dates else fallback_date,
                display_config={"mode": "both", "dayWidth": 32, "chartHeight": 520},
            )
            session.add(timeline)
            await session.flush()

            lane_by_name: dict[str, TimelineLane] = {}
            resolved: dict[str, dict[str, Any]] = {}
            schedules: list[TimelineTask] = []
            tasks: list[Task] = []
            assignment_specs: list[tuple[Task, str, str, int]] = []
            dependency_specs: list[tuple[str, str, int]] = []

            async def lane_for(label: str) -> TimelineLane:
                lane_label = normalized(label) or config.get("default_lane", "Imported work")
                key = lane_label.casefold()
                if key not in lane_by_name:
                    lane = TimelineLane(timeline_id=timeline.id, label=lane_label[:200], sort_order=len(lane_by_name))
                    session.add(lane)
                    await session.flush()
                    lane_by_name[key] = lane
                return lane_by_name[key]

            for sibling_order, row in enumerate(sheet_rows):
                mapped = row["mapped"]
                outline = normalized(mapped.get("outline")) or str(sibling_order + 1)
                parent_outline = nearest_parent_outline(outline, resolved)
                parent = resolved.get(parent_outline) if parent_outline else None
                explicit_start = parse_date(mapped.get("start"), formats)
                explicit_finish = parse_date(mapped.get("finish"), formats)
                inherited_start = parent["schedule"].start_date if parent else None
                ancestry_has_source_start = bool(parent and parent["has_source_start"])
                start = explicit_start or inherited_start or fallback_date
                finish = explicit_finish or inherited_start or fallback_date
                warnings: dict[str, bool] = {}
                if not explicit_start and not ancestry_has_source_start:
                    warnings["start"] = True
                if not explicit_finish and not ancestry_has_source_start:
                    warnings["finish"] = True
                if finish < start:
                    finish = start
                status_text = normalized(mapped.get("status")).casefold()
                status = status_mapping.get(status_text, "not_started")
                progress = int(progress_defaults.get(status, 0))
                lane = parent["lane"] if parent else await lane_for(normalized(mapped.get("lane")))
                metadata = {**row["metadata"]}
                for key in ("priority", "duration"):
                    value = mapped.get(key)
                    if value not in (None, ""):
                        metadata[key.title()] = value
                if warnings:
                    metadata["_costruct_date_warnings"] = warnings
                    summary["warnings"].append({"sheet": sheet_name, "row": row["row_number"], "outline": outline, "missing": sorted(warnings)})
                milestone_text = normalized(mapped.get("milestone")).casefold()
                task_object = await create_model_object(session, project_id=project.id, object_type="activity", name=normalized(mapped.get("activity")))
                task = Task(
                    model_object_id=task_object.id, project_id=project.id, title=task_object.name,
                    status=status, progress=progress, is_milestone=milestone_text in {"yes", "y", "true", "1"},
                    metadata_values=metadata,
                )
                session.add(task)
                await session.flush()
                schedule = TimelineTask(
                    timeline_id=timeline.id, task_id=task.id,
                    parent_id=parent["schedule"].id if parent else None,
                    sibling_order=sibling_order, lane_id=lane.id, stack_index=0,
                    start_date=start, finish_date=finish,
                )
                session.add(schedule)
                await session.flush()
                resolved[outline] = {
                    "schedule": schedule, "task": task, "lane": lane,
                    "has_source_start": bool(explicit_start or ancestry_has_source_start),
                }
                schedules.append(schedule)
                tasks.append(task)
                dependency_specs.append((outline, normalized(mapped.get("dependencies")), row["row_number"]))
                for responsibility, raw_names in row["assignment_sources"]:
                    for name in (normalized(value) for value in split_pattern.split(raw_names)):
                        if name and name.casefold() not in ignored_people:
                            assignment_specs.append((task, responsibility, name, row["row_number"]))

            by_id = {item.id: item for item in schedules}
            for schedule in reversed(schedules):
                cursor = schedule
                while cursor.parent_id and cursor.parent_id in by_id:
                    parent_schedule = by_id[cursor.parent_id]
                    parent_schedule.start_date = min(parent_schedule.start_date, cursor.start_date)
                    parent_schedule.finish_date = max(parent_schedule.finish_date, cursor.finish_date)
                    cursor = parent_schedule
            timeline.range_start = min(item.start_date for item in schedules)
            timeline.range_end = max(item.finish_date for item in schedules)

            assignment_keys: set[tuple[Any, Any, str]] = set()
            for task, responsibility, name, row_number in assignment_specs:
                member, _membership, created = await ensure_named_project_user(
                    session, project_id=project.id, display_name=name,
                )
                if created:
                    summary["created_project_users"].append({"name": member.display_name, "user_id": str(member.id), "source_row": row_number})
                key = (task.id, member.id, responsibility)
                if key in assignment_keys:
                    continue
                assignment_keys.add(key)
                session.add(TaskAssignment(
                    task_id=task.id, user_id=member.id, subject_key=f"user:{member.id}",
                    subject_label=member.display_name, responsibility=responsibility,
                ))

            dependency_count = 0
            dependency_keys: set[tuple[Any, Any]] = set()
            for successor_outline, raw_dependencies, row_number in dependency_specs:
                successor = resolved[successor_outline]["schedule"]
                for token in (normalized(value) for value in re.split(r"[,;]+", raw_dependencies)):
                    if not token:
                        continue
                    reference = token.split()[0]
                    predecessor_data = resolved.get(reference)
                    if not predecessor_data:
                        summary["warnings"].append({"sheet": sheet_name, "row": row_number, "dependency": token, "reason": "unresolved predecessor"})
                        continue
                    predecessor = predecessor_data["schedule"]
                    key = (predecessor.id, successor.id)
                    if predecessor.id == successor.id or key in dependency_keys:
                        continue
                    dependency_keys.add(key)
                    session.add(TimelineDependency(
                        timeline_id=timeline.id, predecessor_id=predecessor.id,
                        successor_id=successor.id, dependency_type="finish_to_start", lag_days=0,
                    ))
                    dependency_count += 1

            summary["timelines"].append({
                "id": str(timeline.id), "model_object_id": str(timeline.model_object_id),
                "name": timeline.name, "sheet": sheet_name, "activities": len(tasks),
                "lanes": len(lane_by_name), "dependencies": dependency_count,
                "range_start": timeline.range_start.isoformat(), "range_end": timeline.range_end.isoformat(),
            })

        await session.commit()
        return summary


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Import a mapped XLSX workbook into Costruct timelines.")
    parser.add_argument("--workbook", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--project-name", default="Transition Governance Import Demo")
    parser.add_argument("--board-name", default="Imported timelines")
    parser.add_argument("--owner-email", default="demo@example.com")
    parser.add_argument("--owner-password", default="demo-password")
    parser.add_argument("--replace-project", action="store_true")
    parser.add_argument("--replace-timelines", action="store_true")
    values = parser.parse_args()
    if not values.workbook.is_file():
        parser.error(f"Workbook not found: {values.workbook}")
    if not values.config.is_file():
        parser.error(f"Configuration not found: {values.config}")
    return values


if __name__ == "__main__":
    print(json.dumps(asyncio.run(import_workbook(arguments())), indent=2))
