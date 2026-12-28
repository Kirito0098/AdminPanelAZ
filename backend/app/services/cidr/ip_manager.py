"""Provider CIDR enable/disable and sync to AntiZapret config (ported from AdminAntizapret)."""

from pathlib import Path

from app.services.cidr.constants import IP_FILES
from app.services.cidr.line_counts import count_nonempty_lines, remember_line_count
from app.services.cidr.list_files import write_list_bytes


def provider_prefix(fname: str) -> str:
    """Provider slug shared by list file and include file names."""
    if fname.endswith("-ips.txt"):
        return fname[: -len("-ips.txt")]
    if fname.endswith(".txt"):
        return fname[: -len(".txt")]
    return fname


def masked_include_name(fname: str) -> str:
    """Node-side include file name of an enabled provider."""
    return f"AP-{provider_prefix(fname)}-include-ips.txt"


class IpManager:
    def __init__(self, list_dir: Path, config_dir: Path):
        self.list_dir = list_dir
        self.config_dir = config_dir

    def _provider_prefix(self, fname: str) -> str:
        return provider_prefix(fname)

    def _masked_include_path(self, fname: str) -> Path:
        return self.config_dir / masked_include_name(fname)

    def _legacy_masked_path(self, fname: str) -> Path:
        return self.config_dir / f"{self._provider_prefix(fname)}-include-ips.txt"

    def list_ip_files(self) -> dict:
        return IP_FILES.copy()

    def get_file_states(self) -> dict[str, bool]:
        states: dict[str, bool] = {}
        for fname in self.list_ip_files():
            states[fname] = (
                self._masked_include_path(fname).exists()
                or self._legacy_masked_path(fname).exists()
            )
        return states

    def get_source_states(self) -> dict[str, bool]:
        states: dict[str, bool] = {}
        for fname in self.list_ip_files():
            states[fname] = (
                (self.list_dir / fname).exists()
                or self._masked_include_path(fname).exists()
            )
        return states

    def _count_cidrs(self, path: Path) -> int:
        return count_nonempty_lines(path)

    def enable_file(self, fname: str) -> int:
        source = self.list_dir / fname
        if not source.exists():
            raise FileNotFoundError(fname)

        self.config_dir.mkdir(parents=True, exist_ok=True)
        target = self._masked_include_path(fname)
        write_list_bytes(target, source.read_bytes())

        legacy = self._legacy_masked_path(fname)
        if legacy.exists():
            legacy.unlink(missing_ok=True)

        count = self._count_cidrs(source)
        remember_line_count(target, count)
        return count

    def disable_file(self, fname: str) -> int:
        removed = 0
        masked = self._masked_include_path(fname)
        if masked.exists():
            removed = self._count_cidrs(masked)
            masked.unlink(missing_ok=True)

        legacy = self._legacy_masked_path(fname)
        if legacy.exists():
            if not removed:
                removed = self._count_cidrs(legacy)
            legacy.unlink(missing_ok=True)

        return removed

    def sync_enabled_from_list(
        self, *, only: list[str] | None = None, contents: dict[str, str] | None = None
    ) -> dict:
        """Refresh the include files of enabled providers from ``contents`` or from the list files."""
        if contents is not None:
            only = list(contents)
        synced_files = 0
        updated_files = 0
        missing_sources: list[str] = []
        synced: list[str] = []
        updated: list[str] = []

        for fname, enabled in self.get_file_states().items():
            if not enabled or (only is not None and fname not in only):
                continue

            source = self.list_dir / fname
            if contents is None and not source.exists():
                missing_sources.append(fname)
                continue

            target = self._masked_include_path(fname)
            self.config_dir.mkdir(parents=True, exist_ok=True)

            source_data = contents[fname].encode() if contents is not None else source.read_bytes()
            target_data = target.read_bytes() if target.exists() else None

            if source_data != target_data:
                write_list_bytes(target, source_data)
                updated_files += 1
                updated.append(fname)

            legacy = self._legacy_masked_path(fname)
            if legacy.exists():
                legacy.unlink(missing_ok=True)

            synced_files += 1
            synced.append(fname)

        return {
            "synced_files": synced_files,
            "updated_files": updated_files,
            "missing_sources": missing_sources,
            "synced": synced,
            "updated": updated,
        }

    def restore_source_from_config(self) -> dict[str, bool]:
        restored: dict[str, bool] = {}
        self.list_dir.mkdir(parents=True, exist_ok=True)
        for fname in self.list_ip_files():
            list_path = self.list_dir / fname
            ap_path = self._masked_include_path(fname)
            if not list_path.exists() and ap_path.exists():
                try:
                    write_list_bytes(list_path, ap_path.read_bytes())
                    restored[fname] = True
                except OSError:
                    restored[fname] = False
        return restored
