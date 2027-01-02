"""Synthetic stage and generated entrypoint tests. No freezer or old runtime."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from scripts.build import prepare_rc_stage


_ROOT = Path(__file__).resolve().parents[1]
_MANIFEST = Path("apps/desktop_electron/build/rc-test-identity.json")


class RcBackendStageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.manifest = json.loads((_ROOT / _MANIFEST).read_text(encoding="utf-8"))
        (self.root / _MANIFEST).parent.mkdir(parents=True)
        (self.root / _MANIFEST).write_text(json.dumps(self.manifest), encoding="utf-8")

    def test_new_stage_names_and_paired_identity_are_separate_from_legacy(self):
        legacy = self.root / "dist" / "_build" / "backend-release" / "NetConsoleBackend.exe"
        legacy.parent.mkdir(parents=True)
        legacy.write_bytes(b"legacy sentinel")
        plans = []
        for kind in ("installed", "portable"):
            stage = prepare_rc_stage.prepare_stage(self.root, kind)
            self.assertEqual(stage.parent, self.root / "dist" / "_v2_rc_isolated_stages")
            self.assertEqual({file.name for file in stage.iterdir()}, {
                "electron-package-metadata.json", "rc_backend_entry.py", "rc-stage.json",
            })
            plan = json.loads((stage / "rc-stage.json").read_text(encoding="utf-8"))
            plans.append(plan)
            metadata = json.loads((stage / "electron-package-metadata.json").read_text(encoding="utf-8"))
            paired = metadata["netconsoleRcTestIdentity"]
            self.assertEqual(paired, {key: plan[key] for key in paired})
            self.assertEqual(plan["artifactKind"], kind)
            self.assertFalse(plan["buildEnabled"])
            freeze = plan["freezePlan"]
            self.assertFalse(freeze["enabled"])
            self.assertEqual(freeze["analysisEntryPoint"], "rc_backend_entry.py")
            self.assertEqual(freeze["exeName"], plan["backendExecutableName"])
            self.assertEqual(freeze["collectName"], plan["backendExecutableName"])
            self.assertEqual(freeze["specFile"], f'{freeze["exeName"]}.spec')
            self.assertEqual(freeze["analysisToc"], f'_rc_freeze_work/{freeze["exeName"]}/Analysis-00.toc')
            self.assertTrue(freeze["expectedExecutable"].startswith("_rc_frozen/"))
            self.assertFalse((stage / freeze["workPath"]).exists())
            self.assertFalse((stage / freeze["distPath"]).exists())
        self.assertNotEqual(plans[0]["backendExecutableName"], plans[1]["backendExecutableName"])
        self.assertNotEqual(plans[0]["backendDataNamespace"], plans[1]["backendDataNamespace"])
        self.assertEqual(legacy.read_bytes(), b"legacy sentinel")

    @unittest.skipUnless(shutil.which("node"), "Node is needed to compare Electron build metadata")
    def test_generated_electron_metadata_matches_the_real_projection(self):
        probe = _ROOT / "apps" / "desktop_electron" / "scripts" / "rc-identity-preflight.mjs"
        for kind in ("installed", "portable"):
            stage = prepare_rc_stage.prepare_stage(self.root, kind)
            result = subprocess.run([shutil.which("node"), str(probe), "--describe", kind],
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            projection = json.loads(result.stdout)
            metadata = json.loads((stage / "electron-package-metadata.json").read_text(encoding="utf-8"))
            self.assertEqual(metadata, projection["packageMetadata"])
            self.assertFalse(projection["buildEnabled"])

    @unittest.skipUnless(shutil.which("node"), "Node is needed to validate Python/Electron pairing")
    def test_generated_backend_description_passes_the_closed_electron_pair_contract(self):
        validator = _ROOT / "apps" / "desktop_electron" / "src" / "main" / "rc-packaged-identity.mjs"
        check = (
            'import { readFileSync } from "node:fs";'
            'const { matchesClosedRcPackagedPair } = await import(process.argv[1]);'
            'const [manifest, descriptor, basename] = JSON.parse(readFileSync(0, "utf8"));'
            'if (!matchesClosedRcPackagedPair(manifest, descriptor, basename)) process.exitCode = 1;'
        )
        for kind in ("installed", "portable"):
            with self.subTest(kind=kind):
                stage = prepare_rc_stage.prepare_stage(self.root, kind)
                manifest = json.loads((stage / "electron-package-metadata.json").read_text(encoding="utf-8"))
                freeze = json.loads((stage / "rc-stage.json").read_text(encoding="utf-8"))["freezePlan"]
                description = subprocess.run(
                    [sys.executable, "-I", str(stage / "rc_backend_entry.py"), "--describe-rc-backend"],
                    capture_output=True, text=True, timeout=10, check=True,
                )
                result = subprocess.run(
                    [shutil.which("node"), "--input-type=module", "-e", check, validator.as_uri()],
                    input=json.dumps([manifest, json.loads(description.stdout), Path(freeze["expectedExecutable"]).name]),
                    capture_output=True, text=True, timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_detached_generated_entrypoint_has_identity_but_never_dispatches(self):
        stage = prepare_rc_stage.prepare_stage(self.root, "portable")
        detached = self.root / "detached.py"
        detached.write_bytes((stage / "rc_backend_entry.py").read_bytes())
        legacy_data = self.root / "legacy-data"
        env = {**os.environ,
               "NETCONSOLE_SMOKE_TEST": "1",
               "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "1",
               "NETCONSOLE_DATA_ROOT": str(legacy_data)}
        describe = subprocess.run([sys.executable, "-I", str(detached), "--describe-rc-backend"],
                                  env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(describe.returncode, 0, describe.stderr)
        self.assertEqual(json.loads(describe.stdout), prepare_rc_stage.identity_plan(self.manifest, "portable"))
        for arguments in (
            [], ["--electron-backend"], ["--local-network-service-worker"],
            ["--validate-data-root", str(legacy_data)], ["--allow-production-write"],
            ["--describe-rc-backend", "--electron-backend"],
        ):
            with self.subTest(arguments=arguments):
                result = subprocess.run([sys.executable, "-I", str(detached), *arguments],
                                        env=env, capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 78)
                self.assertIn("NETCONSOLE_RC_BACKEND_STARTUP_BLOCKED", result.stderr)
                self.assertEqual(result.stdout, "")
        self.assertFalse(legacy_data.exists())

    def test_rejects_old_and_colliding_names_before_writing(self):
        manifest = copy.deepcopy(self.manifest)
        manifest["installed"]["backendExecutableName"] = "NetConsoleBackend"
        with self.assertRaises(ValueError):
            prepare_rc_stage.identity_plan(manifest, "installed")
        manifest["installed"]["backendExecutableName"] = manifest["portable"]["backendExecutableName"].lower()
        with self.assertRaises(ValueError):
            prepare_rc_stage.identity_plan(manifest, "portable")
        (self.root / _MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaises(ValueError):
            prepare_rc_stage.prepare_stage(self.root, "portable")
        self.assertFalse((self.root / "dist").exists())

    def test_rejects_redirected_output_directory(self):
        diverted = self.root / "diverted"
        diverted.mkdir()
        try:
            (self.root / "dist").symlink_to(diverted, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"Creating directory symlinks is unavailable: {exc.__class__.__name__}")
        with self.assertRaises(ValueError):
            prepare_rc_stage.prepare_stage(self.root, "installed")
        self.assertEqual(list(diverted.iterdir()), [])

    def test_staging_same_kind_twice_does_not_update_first_stage(self):
        first = prepare_rc_stage.prepare_stage(self.root, "installed")
        saved = {file.name: file.read_bytes() for file in first.iterdir()}
        second = prepare_rc_stage.prepare_stage(self.root, "installed")
        self.assertNotEqual(first, second)
        self.assertEqual({file.name: file.read_bytes() for file in first.iterdir()}, saved)
