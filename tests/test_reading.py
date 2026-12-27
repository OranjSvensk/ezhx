import unittest

from ezhx.providers.reading import only_reads


class ReadingTests(unittest.TestCase):
    def test_reading(self):
        for command in ("ls", "/bin/bash -lc \"rg -n '\"'^'\"\\\\s*(async\\\\s+)?def\\\\s+' app.py\"", "/bin/bash -lc \"cd src/client && cat Focus.luau && grep -nE 'Focus|Size =' Pass.luau\"", "/bin/bash -lc \"sed -n '117,130p;165,179p; 350,375p' src/Pass.luau\"", '/bin/bash -lc ls', "/bin/bash -lc \"git ls-files | grep -Ei 'focus|gamepad' | head -60; rg -l 'SelectedObject' src | head -30\"",
                        "/bin/bash -lc \"sed -n '1,240p' README.md && printf '\\\\n---\\\\n' && rg --files ideas | sort\"", "bash -lc 'git diff --check && git status --short'",
                        "bash -lc 'find src -name \"*.luau\" 2>/dev/null | wc -l'", "bash -lc 'rg -n \"foo\\(\" src'", "bash -lc 'git --no-pager log --oneline -5'", "bash -lc \"cut -d: -f1 a | uniq -c\"", "bash -lc 'grep -n \"a;b|c>d\" x'", "bash -lc 'rg \"end$\" src'", "bash -lc 'rg -g \"*.{lua,luau}\" x src'"):
            with self.subTest(command):
                self.assertTrue(only_reads(command))

    def test_anything_else(self):
        for script in ("rm a", "ls > a", "ls >> a", "cat < a", "ls & rm a", "ls\nrm a", "ls; rm a", "ls || rm a", "echo $(rm a)", "echo `rm a`", "echo \"$(rm a)\"", "echo \"`rm a`\"", "cat <(rm a)", "(rm a)",
                       "sed -i s/a/b/ x", "sed -n 'w x' a", "sed -n '1p;w x' a", "sed -n '1p;e rm a' b", "sed -n 1p; rm a", "cd a && rm b", "cd $(rm a)", "sed -n '1p' -i a", "sed -n '1e rm a' b", "sort -o a b", "sort -uo a b", "sort --compress-program=x a", "uniq a b", "find . -delete", "find . -exec rm {} +",
                       "find . -fprint a", "rg --pre x a", "rg -z a", "git push", "git -c core.pager=x log", "git diff --output=a", "git diff --ext-diff", "git grep -Ox a", "git checkout .", "env ls", "X=1 ls", "python3 -c 1",
                       "curl x", "tee a", "xargs rm", "awk 1", "", "ls |", "ls 2> a", "ls 2>/dev/nullx", "ls &> a", "echo ${x:=y}", "'", "sort \";\" ls -o a", "sort \\; ls -o a", "sort {-o,a} b", "sort $X", "echo \"it's $(rm a) it's\"", "echo $'a'", "ls # '\nrm a'", "git diff --outp=a", "ls;;rm a", "ls |& tee a", "file -C -m a"):
            with self.subTest(script):
                self.assertFalse(only_reads(script))
                import shlex
                self.assertFalse(only_reads("/bin/bash -lc " + shlex.quote(script)))


if __name__ == "__main__":
    unittest.main()
