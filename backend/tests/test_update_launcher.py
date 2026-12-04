"""Comprueba el registro del lanzador sin conectar ni modificar Docker."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from actualizar_docker import run_logged


def test_error_output_is_visible_logged_and_keeps_failure_code(tmp_path, capsys):
    work = tmp_path / 'carpeta con espacios'
    work.mkdir()
    log = work / 'private' / 'actualizacion.log'
    script = "import sys; print('Progreso…', flush=True); print('Fallo de prueba', file=sys.stderr); sys.exit(7)"
    code = run_logged([sys.executable, '-c', script], log, work)
    saved = log.read_text(encoding='utf-8')
    assert code == 7
    assert 'Progreso…' in saved and 'Fallo de prueba' in saved
    assert saved == capsys.readouterr().out
    assert 'código 7' in saved


def test_success_replaces_previous_result_and_uses_project_directory(tmp_path, capsys):
    log = tmp_path / 'actualizacion.log'
    log.write_text('error anterior', encoding='utf-8')
    script = "from pathlib import Path; print(Path.cwd().name)"
    assert run_logged([sys.executable, '-c', script], log, tmp_path) == 0
    saved = log.read_text(encoding='utf-8')
    assert 'error anterior' not in saved
    assert tmp_path.name in saved
    assert 'código 0' in saved


def test_missing_executable_is_logged_without_claiming_success(tmp_path, capsys):
    log = tmp_path / 'actualizacion.log'
    code = run_logged([str(tmp_path / 'inexistente.exe')], log, tmp_path)
    assert code == 1
    assert 'No se pudo iniciar el actualizador' in log.read_text(encoding='utf-8')
