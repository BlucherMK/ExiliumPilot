"""YAML asset pack loader and integrity validator for server-specific navigation packs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from exilium_pilot.models.common import AssetValidationError, ServerRegion
from exilium_pilot.models.vision import TemplateSpec
from exilium_pilot.navigation.schema import (
    AnchorGroup,
    AssetManifest,
    PageSpec,
    PopupSpec,
    TransitionAction,
)


def _read_yaml(path: Path) -> Any:
    if not path.is_file():
        raise AssetValidationError(f"Asset YAML file not found: {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise AssetValidationError(f"Failed to parse YAML file {path}: {exc}") from exc
    if raw is None:
        raise AssetValidationError(f"Asset YAML file is empty: {path}")
    return raw


def _extract_entries(raw: Any, wrapper_key: str, source_path: Path) -> list[Any]:
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        if wrapper_key in raw:
            entries = raw[wrapper_key]
            if not isinstance(entries, list):
                raise AssetValidationError(f"Expected list under {wrapper_key!r} in {source_path}.")
            return entries
        return [raw]
    raise AssetValidationError(
        f"Expected mapping or list in {source_path}, got {type(raw).__name__}."
    )


def _collect_group_templates(group: AnchorGroup) -> list[TemplateSpec]:
    templates: list[TemplateSpec] = []
    for anchor in group.items:
        if anchor.kind == "template" and anchor.template is not None:
            templates.append(anchor.template)
    return templates


def _collect_action_templates(action: TransitionAction) -> list[TemplateSpec]:
    if action.kind == "click_template" and action.template is not None:
        return [action.template]
    return []


class AssetLoader:
    """Loads and validates declarative navigation asset packs under ``assets/<server>/``."""

    def __init__(self, assets_root: Path, server: ServerRegion = "cn") -> None:
        self.assets_root = Path(assets_root)
        self.server = server

    @property
    def server_dir(self) -> Path:
        """Root directory for the configured server region."""
        return self.assets_root / self.server

    @property
    def templates_dir(self) -> Path:
        """Directory storing template PNG files for the configured server region."""
        return self.server_dir / "templates"

    def load_manifest(self) -> AssetManifest:
        """Load and validate ``manifest.yaml`` for the configured server region."""
        manifest_path = self.server_dir / "manifest.yaml"
        raw = _read_yaml(manifest_path)
        try:
            return AssetManifest.model_validate(raw)
        except ValidationError as exc:
            raise AssetValidationError(f"Invalid manifest {manifest_path}: {exc}") from exc

    def _load_pages_from_file(self, path: Path) -> list[PageSpec]:
        raw = _read_yaml(path)
        entries = _extract_entries(raw, "pages", path)
        pages: list[PageSpec] = []
        for idx, entry in enumerate(entries):
            try:
                pages.append(PageSpec.model_validate(entry))
            except ValidationError as exc:
                raise AssetValidationError(f"Invalid page entry #{idx} in {path}: {exc}") from exc
        return pages

    def load_pages(self) -> list[PageSpec]:
        """Load all ``pages/*.yaml`` files sorted deterministically by filename."""
        pages_dir = self.server_dir / "pages"
        if not pages_dir.is_dir():
            raise AssetValidationError(f"Pages directory not found: {pages_dir}")
        pages: list[PageSpec] = []
        for yaml_path in sorted(pages_dir.glob("*.yaml"), key=lambda p: p.name):
            pages.extend(self._load_pages_from_file(yaml_path))
        return pages

    def _load_popups_from_file(self, path: Path) -> list[PopupSpec]:
        raw = _read_yaml(path)
        entries = _extract_entries(raw, "popups", path)
        popups: list[PopupSpec] = []
        for idx, entry in enumerate(entries):
            try:
                popups.append(PopupSpec.model_validate(entry))
            except ValidationError as exc:
                raise AssetValidationError(f"Invalid popup entry #{idx} in {path}: {exc}") from exc
        return popups

    def load_popups(self) -> list[PopupSpec]:
        """Load all ``popups/*.yaml`` files sorted deterministically by filename."""
        popups_dir = self.server_dir / "popups"
        if not popups_dir.is_dir():
            return []
        popups: list[PopupSpec] = []
        for yaml_path in sorted(popups_dir.glob("*.yaml"), key=lambda p: p.name):
            popups.extend(self._load_popups_from_file(yaml_path))
        return popups

    def _check_template_path(
        self,
        tpl: TemplateSpec,
        owner: str,
        errors: list[str],
        *,
        require_exists: bool = True,
    ) -> None:
        rel = Path(tpl.path)
        if rel.is_absolute():
            errors.append(f"{owner}: template path must be relative: {tpl.path!r}")
            return
        tpl_root = self.templates_dir.resolve()
        candidate = (tpl_root / rel).resolve()
        if tpl_root not in candidate.parents:
            errors.append(f"{owner}: template path escapes templates_dir: {tpl.path!r}")
            return
        if require_exists and not candidate.is_file():
            errors.append(f"{owner}: missing template file: {tpl.path!r}")

    def validate_asset_pack(self, require_templates: bool = False) -> list[str]:
        """Validate manifest, pages, popups, transition targets, and optional template files."""
        errors: list[str] = []

        try:
            manifest = self.load_manifest()
            if manifest.server != self.server:
                errors.append(
                    f"Manifest server {manifest.server!r} does not match loader {self.server!r}."
                )
        except AssetValidationError as exc:
            errors.append(str(exc))

        pages: list[PageSpec] = []
        pages_dir = self.server_dir / "pages"
        if not pages_dir.is_dir():
            errors.append(f"Pages directory not found: {pages_dir}")
        else:
            for yaml_path in sorted(pages_dir.glob("*.yaml"), key=lambda p: p.name):
                try:
                    pages.extend(self._load_pages_from_file(yaml_path))
                except AssetValidationError as exc:
                    errors.append(str(exc))

        seen_page_ids: set[str] = set()
        for page in pages:
            if page.id in seen_page_ids:
                errors.append(f"Duplicate page id: {page.id!r}")
            seen_page_ids.add(page.id)

        for page in pages:
            for trans in page.transitions:
                if trans.target not in seen_page_ids:
                    errors.append(
                        f"Page {page.id!r} transition targets unknown page {trans.target!r}."
                    )
            for tpl in _collect_group_templates(page.anchors):
                self._check_template_path(
                    tpl, f"page:{page.id}", errors, require_exists=require_templates
                )
            for trans in page.transitions:
                for tpl in _collect_action_templates(trans.action):
                    self._check_template_path(
                        tpl,
                        f"page:{page.id}->{trans.target}",
                        errors,
                        require_exists=require_templates,
                    )

        popups: list[PopupSpec] = []
        popups_dir = self.server_dir / "popups"
        if popups_dir.is_dir():
            for yaml_path in sorted(popups_dir.glob("*.yaml"), key=lambda p: p.name):
                try:
                    popups.extend(self._load_popups_from_file(yaml_path))
                except AssetValidationError as exc:
                    errors.append(str(exc))

        seen_popup_ids: set[str] = set()
        for popup in popups:
            if popup.id in seen_popup_ids:
                errors.append(f"Duplicate popup id: {popup.id!r}")
            seen_popup_ids.add(popup.id)
            for tpl in _collect_group_templates(popup.detect):
                self._check_template_path(
                    tpl, f"popup:{popup.id}", errors, require_exists=require_templates
                )
            for tpl in _collect_action_templates(popup.dismiss_action):
                self._check_template_path(
                    tpl,
                    f"popup:{popup.id}:dismiss",
                    errors,
                    require_exists=require_templates,
                )

        return errors
