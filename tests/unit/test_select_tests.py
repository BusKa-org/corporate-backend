from scripts.select_tests import changed_old_lines, pick

SOURCE = """\
LIMIT = 3


def soma(a, b):
    total = a + b
    return total


def criar_app():
    return object()
"""

# Line -> coverage contexts, as `--cov-context=test` records them.
CONTEXTS = {
    1: [""],
    4: [""],
    5: ["tests/unit/test_soma.py::test_soma|run"],
    6: ["tests/unit/test_soma.py::test_soma|run"],
    10: ["tests/integration/test_a.py::test_x|setup"],
}


def exists(path):
    return True


def selecionar(path, lines):
    return pick({path: (lines, SOURCE, CONTEXTS)}, exists)


def test_mudanca_dentro_de_funcao_escolhe_os_testes_que_a_rodaram():
    assert selecionar("app/services/x.py", [5]) == {"tests/unit/test_soma.py"}


def test_insercao_logo_apos_o_def_conta_como_corpo():
    assert selecionar("app/services/x.py", [4.5]) == {"tests/unit/test_soma.py"}


def test_codigo_de_import_roda_tudo():
    assert selecionar("app/services/x.py", [1]) is None
    assert selecionar("app/services/x.py", [4]) is None  # signature


def test_codigo_so_de_setup_roda_tudo():
    assert selecionar("app/services/x.py", [10]) is None


def test_arquivo_global_novo_ou_fora_do_mapa_roda_tudo():
    assert selecionar("app/core/config.py", [5]) is None
    assert pick({"app/services/novo.py": ([1], None, None)}, exists) is None
    assert pick({"app/services/x.py": ([5], SOURCE, None)}, exists) is None
    assert pick({"migrations/versions/x.py": ([], None, None)}, exists) is None
    assert pick({"tests/conftest.py": ([], None, None)}, exists) is None


def test_docs_nao_rodam_nada_e_teste_alterado_roda_ele_mesmo():
    assert pick({"docs/a.md": ([], None, None)}, exists) == set()
    assert pick({"tests/unit/test_b.py": ([], None, None)}, exists) == {"tests/unit/test_b.py"}


def test_le_as_linhas_antigas_do_diff():
    diff = "@@ -5 +5 @@\n@@ -10,2 +9,0 @@\n@@ -20,0 +19,3 @@\n"
    assert changed_old_lines(diff) == [5, 10, 11, 20.5]
