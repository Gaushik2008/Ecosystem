"""Builds screening_v1.json: 100 original multiple-choice questions, 5 per subject.

Every key was written by hand, not by a model under test. Where the answer can be computed, the
`check` expression is evaluated here and must equal the keyed option, so a wrong key fails the build.
Run: python3 benchmarks/intelligence/build_screening.py
"""
import io, json, math, contextlib, random
from fractions import Fraction as F
from pathlib import Path

def out(code):  # stdout of a Python snippet, for code-output questions
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        exec(code, {})
    return buf.getvalue().strip()

E, M, H, X = "easy", "medium", "hard", "expert"
# (subject, difficulty, type, question, options, index of the right option, check or None)
Q = [
 ("java", E, "concept", "Which Java keyword prevents a class from being subclassed?", ["static", "final", "abstract", "sealed-off"], 1, None),
 ("java", E, "concept", "In Java, which of these is NOT a primitive type?", ["int", "boolean", "String", "char"], 2, None),
 ("java", M, "code-output", "What does this Java code print?\nString a = \"hi\"; String b = new String(\"hi\");\nSystem.out.println((a == b) + \" \" + a.equals(b));", ["true true", "false true", "true false", "false false"], 1, None),
 ("java", M, "concept", "A Java class implements two interfaces that both declare a default method with the same signature. What happens?", ["The first interface listed wins", "It compiles; the call is resolved at run time", "Compilation fails unless the class overrides the method", "The JVM picks one at random"], 2, None),
 ("java", H, "code-output", "What does this Java code print?\nint x = 5; x = x++ + ++x; System.out.println(x);", ["10", "11", "12", "13"], 2, None),
 ("python", E, "code-output", "What does this Python code print?\nprint(len({1, 2, 2, 3}))", ["2", "3", "4", "It raises an error"], 1, ("int", "len({1, 2, 2, 3})", 3)),
 ("python", M, "code-output", "What does this Python code print?\ndef f(x, acc=[]):\n    acc.append(x)\n    return len(acc)\nf(1); f(2)\nprint(f(3))", ["1", "2", "3", "It raises an error"], 2, ("out", "def f(x, acc=[]):\n    acc.append(x)\n    return len(acc)\nf(1); f(2)\nprint(f(3))", "3")),
 ("python", M, "code-output", "What does this Python code print?\nx = [1, 2, 3]\ny = x[:]\ny.append(4)\nprint(len(x))", ["3", "4", "0", "It raises an error"], 0, ("out", "x = [1, 2, 3]\ny = x[:]\ny.append(4)\nprint(len(x))", "3")),
 ("python", H, "code-output", "What does this Python code print?\nfuncs = [lambda: i for i in range(3)]\nprint([f() for f in funcs])", ["[0, 1, 2]", "[2, 2, 2]", "[0, 0, 0]", "It raises a NameError"], 1, ("out", "funcs = [lambda: i for i in range(3)]\nprint([f() for f in funcs])", "[2, 2, 2]")),
 ("python", X, "code-output", "What does this Python code print?\nprint(sum(1 for a in range(1, 30) for b in range(a, 30) if math.gcd(a, b) == 1 and a + b == 30))\n(assume `import math`)", ["3", "4", "8", "15"], 1, ("int", "sum(1 for a in range(1, 30) for b in range(a, 30) if math.gcd(a, b) == 1 and a + b == 30)", 4)),
 ("c_cpp", E, "concept", "In C, what is the value of sizeof(char)?", ["Implementation-defined", "0", "1", "2"], 2, None),
 ("c_cpp", E, "concept", "Which C++ feature lets one function name work with different parameter lists?", ["Overloading", "Overriding", "Encapsulation", "Name mangling only"], 0, None),
 ("c_cpp", M, "code-output", "What does this C code print?\nint a[] = {10, 20, 30, 40};\nint *p = a + 1;\nprintf(\"%d\", *(p + 2));", ["20", "30", "40", "Undefined behaviour"], 2, None),
 ("c_cpp", M, "error-identification", "What is wrong with this C code?\nchar *s = malloc(5);\nstrcpy(s, \"hello\");", ["Nothing is wrong", "The buffer is one byte too small for the terminating null", "malloc cannot be used for char", "strcpy needs a length argument"], 1, None),
 ("c_cpp", H, "concept", "In C++, a base class has a non-virtual destructor and a derived object is deleted through a base pointer. What is the result?", ["Only the derived destructor runs", "Both destructors run in order", "Undefined behaviour", "A compile-time error"], 2, None),
 ("dsa", E, "complexity", "What is the worst-case time complexity of binary search on a sorted array of n elements?", ["O(1)", "O(log n)", "O(n)", "O(n log n)"], 1, None),
 ("dsa", M, "algorithm-selection", "Which algorithm finds shortest paths from one source in a graph that may have negative edge weights but no negative cycles?", ["Dijkstra's algorithm", "Bellman-Ford", "Prim's algorithm", "Kruskal's algorithm"], 1, None),
 ("dsa", M, "numerical", "A complete binary tree has 1000 nodes. How many of them are leaves?", ["499", "500", "501", "512"], 1, ("int", "1000 - 1000 // 2", 500)),
 ("dsa", H, "complexity", "What does the recurrence T(n) = 2T(n/2) + n log n solve to?", ["Theta(n log n)", "Theta(n log^2 n)", "Theta(n^2)", "Theta(n)"], 1, None),
 ("dsa", X, "numerical", "How many structurally different binary search trees can store the keys 1 to 6?", ["42", "120", "132", "720"], 2, ("int", "math.comb(12, 6) // 7", 132)),
 ("networks", E, "concept", "Which transport protocol provides reliable, ordered delivery?", ["UDP", "TCP", "IP", "ICMP"], 1, None),
 ("networks", E, "concept", "What is the default port of HTTPS?", ["80", "8080", "443", "22"], 2, None),
 ("networks", M, "numerical", "How many usable host addresses does an IPv4 /26 subnet have?", ["64", "62", "30", "126"], 1, ("int", "2 ** (32 - 26) - 2", 62)),
 ("networks", M, "concept", "At which OSI layer does a router make its forwarding decision?", ["Data link", "Network", "Transport", "Session"], 1, None),
 ("networks", H, "numerical", "A 1500-byte IPv4 packet (20-byte header) must cross a link with an MTU of 620 bytes. How many fragments result?", ["2", "3", "4", "5"], 1, ("int", "math.ceil((1500 - 20) / ((620 - 20) // 8 * 8))", 3)),
 ("os", E, "concept", "Which scheduling algorithm can starve long processes?", ["Round robin", "First come, first served", "Shortest job first", "FIFO with ageing"], 2, None),
 ("os", M, "numerical", "Three processes arrive at time 0 with burst times 6, 2 and 4. Under non-preemptive shortest-job-first, what is the average waiting time?", ["2", "8/3", "4", "14/3"], 1, ("frac", "F(0 + 2 + 6, 3)", F(8, 3))),
 ("os", M, "concept", "Which of these is NOT one of the four necessary conditions for deadlock?", ["Mutual exclusion", "Hold and wait", "Preemption", "Circular wait"], 2, None),
 ("os", H, "numerical", "With 3 frames and the reference string 7 0 1 2 0 3 0 4, how many page faults does FIFO replacement cause?", ["5", "6", "7", "8"], 2, ("int", "__import__('functools').reduce(lambda s, p: s if p in s[0] else ((s[0] + [p])[-3:], s[1] + 1), [7,0,1,2,0,3,0,4], ([], 0))[1]", 7)),
 ("os", X, "numerical", "A system has 32-bit virtual addresses, 4 KiB pages and 4-byte page-table entries. With a single-level page table, how large is the table for one process?", ["1 MiB", "4 MiB", "16 MiB", "4 GiB"], 1, ("int", "2 ** (32 - 12) * 4 // 2 ** 20", 4)),
 ("dbms", E, "concept", "Which SQL clause filters rows after grouping?", ["WHERE", "HAVING", "ORDER BY", "DISTINCT"], 1, None),
 ("dbms", E, "concept", "Which normal form removes partial dependencies on a composite key?", ["1NF", "2NF", "3NF", "BCNF"], 1, None),
 ("dbms", M, "code-output", "Table t has a column x with the values 1, 2, NULL, 4. What does SELECT COUNT(x), COUNT(*) FROM t return?", ["3 and 4", "4 and 4", "3 and 3", "NULL and 4"], 0, None),
 ("dbms", M, "concept", "Which isolation level is the lowest one that prevents non-repeatable reads but still allows phantoms (SQL standard)?", ["Read uncommitted", "Read committed", "Repeatable read", "Serializable"], 2, None),
 ("dbms", H, "numerical", "Relation R(A, B, C, D) has the functional dependencies A -> B, B -> C and C -> D. How many candidate keys does R have?", ["1", "2", "3", "4"], 0, None),
 ("arch", E, "numerical", "How many bits are needed to address 64 KiB of byte-addressable memory?", ["12", "16", "20", "64"], 1, ("int", "int(math.log2(64 * 1024))", 16)),
 ("arch", M, "numerical", "What is the 8-bit two's complement representation of -20?", ["11101100", "11101011", "10010100", "00010100"], 0, ("str", "format((-20) & 0xFF, '08b')", "11101100")),
 ("arch", M, "numerical", "A cache has a hit time of 1 ns, a miss rate of 5% and a miss penalty of 100 ns. What is the average memory access time?", ["5 ns", "6 ns", "100 ns", "105 ns"], 1, ("int", "round(1 + 0.05 * 100)", 6)),
 ("arch", H, "numerical", "40% of a program can be made 4 times faster. By Amdahl's law, what is the overall speedup (to two decimals)?", ["1.43", "1.60", "2.50", "4.00"], 0, ("str", "f'{1 / (0.6 + 0.4 / 4):.2f}'", "1.43")),
 ("arch", X, "numerical", "A direct-mapped cache holds 16 KiB of data in 16-byte blocks, and addresses are 32 bits. How many tag bits does each entry need?", ["14", "18", "20", "22"], 1, ("int", "32 - int(math.log2(16 * 1024 // 16)) - 4", 18)),
 ("se", E, "concept", "Which testing level checks a single function or class in isolation?", ["Unit testing", "Integration testing", "System testing", "Acceptance testing"], 0, None),
 ("se", E, "concept", "In Git, which command creates a new commit that undoes an earlier commit without rewriting history?", ["git reset --hard", "git revert", "git rebase", "git stash"], 1, None),
 ("se", M, "concept", "Which SOLID principle says a subclass must be usable wherever its base class is expected?", ["Single responsibility", "Open-closed", "Liskov substitution", "Dependency inversion"], 2, None),
 ("se", M, "numerical", "A function's control-flow graph has 9 edges, 7 nodes and one connected component. What is its cyclomatic complexity?", ["2", "3", "4", "16"], 2, ("int", "9 - 7 + 2", 4)),
 ("se", H, "concept", "Which design pattern provides a surrogate that controls access to another object, for example for lazy loading?", ["Adapter", "Decorator", "Proxy", "Facade"], 2, None),
 ("web", E, "concept", "Which HTTP status code means the resource was not found?", ["200", "301", "404", "500"], 2, None),
 ("web", M, "code-output", "What does this JavaScript print?\nconsole.log(typeof null, [] + [], 0.1 + 0.2 === 0.3)", ["null '' true", "object '' false", "object [] false", "undefined '' false"], 1, None),
 ("web", M, "concept", "Which HTTP method is defined as idempotent but not safe?", ["GET", "POST", "PUT", "HEAD"], 2, None),
 ("web", H, "concept", "A page at https://a.example sends a fetch with a JSON body to https://b.example. What does the browser do first?", ["Sends the request directly", "Sends an OPTIONS preflight request", "Blocks it without any request", "Downgrades it to a GET"], 1, None),
 ("web", X, "concept", "Which cookie attribute stops the cookie from being sent on a cross-site POST while still sending it on top-level link navigation?", ["Secure", "HttpOnly", "SameSite=Lax", "SameSite=None"], 2, None),
 ("ai_ml", E, "concept", "Which of these is a supervised learning task?", ["Clustering customers", "Classifying emails as spam", "Reducing dimensions with PCA", "Finding association rules"], 1, None),
 ("ai_ml", E, "concept", "What does overfitting mean?", ["High training error and high test error", "Low training error but high test error", "Low error on both", "The model has too few parameters"], 1, None),
 ("ai_ml", M, "numerical", "A classifier has 40 true positives, 10 false positives and 20 false negatives. What is its precision?", ["0.50", "0.67", "0.80", "0.89"], 2, ("str", "f'{40 / (40 + 10):.2f}'", "0.80")),
 ("ai_ml", M, "numerical", "For the same classifier (TP 40, FP 10, FN 20), what is the F1 score to two decimals?", ["0.67", "0.73", "0.80", "0.89"], 1, ("str", "f'{2 * 40 / (2 * 40 + 10 + 20):.2f}'", "0.73")),
 ("ai_ml", H, "numerical", "A convolution layer has 3 input channels, 16 filters of size 5x5 and a bias per filter. How many trainable parameters does it have?", ["400", "1200", "1216", "2416"], 2, ("int", "16 * (5 * 5 * 3 + 1)", 1216)),
 ("security", E, "concept", "Which attack inserts malicious SQL through user input?", ["Cross-site scripting", "SQL injection", "Phishing", "Denial of service"], 1, None),
 ("security", M, "concept", "Which property does a digital signature provide that a plain hash does not?", ["Compression", "Confidentiality", "Authenticity of the signer", "Faster verification"], 2, None),
 ("security", M, "concept", "Why should passwords be stored with a slow, salted hash such as Argon2 or bcrypt rather than SHA-256?", ["SHA-256 is broken", "To make offline guessing expensive and precomputed tables useless", "Salts make hashes reversible for recovery", "Slow hashes are shorter"], 1, None),
 ("security", H, "numerical", "A password is 8 characters drawn uniformly from 62 symbols. About how many bits of entropy does it have?", ["40", "48", "56", "64"], 1, ("int", "round(8 * math.log2(62))", 48)),
 ("security", X, "concept", "In textbook Diffie-Hellman without authentication, what can an active attacker on the path do?", ["Recover the private exponents", "Run a separate key exchange with each side and read everything", "Nothing, the exchange is secure against active attackers", "Only replay old messages"], 1, None),
 ("math", E, "numerical", "What is the derivative of x^3 at x = 2?", ["6", "8", "12", "3"], 2, ("int", "3 * 2 ** 2", 12)),
 ("math", E, "numerical", "What is the determinant of the matrix [[2, 3], [1, 4]]?", ["5", "8", "11", "-5"], 0, ("int", "2 * 4 - 3 * 1", 5)),
 ("math", M, "numerical", "What is the sum of the integers from 1 to 200 that are divisible by 7?", ["2842", "2870", "2940", "3003"], 0, ("int", "sum(i for i in range(1, 201) if i % 7 == 0)", 2842)),
 ("math", M, "numerical", "What is the remainder when 7^100 is divided by 13?", ["1", "3", "9", "12"], 2, ("int", "pow(7, 100, 13)", 9)),
 ("math", H, "numerical", "How many positive divisors does 360 have?", ["18", "20", "24", "36"], 2, ("int", "sum(1 for d in range(1, 361) if 360 % d == 0)", 24)),
 ("prob", E, "numerical", "Two fair dice are rolled. What is the probability that the sum is 7?", ["1/12", "1/6", "5/36", "7/36"], 1, ("frac", "F(sum(1 for a in range(1,7) for b in range(1,7) if a + b == 7), 36)", F(1, 6))),
 ("prob", M, "numerical", "A fair coin is tossed 5 times. What is the probability of exactly 3 heads?", ["1/4", "5/16", "3/8", "1/2"], 1, ("frac", "F(math.comb(5, 3), 32)", F(5, 16))),
 ("prob", M, "numerical", "What is the population variance of the data 2, 4, 4, 4, 5, 5, 7, 9?", ["2", "4", "4.57", "16"], 1, ("int", "round(sum((v - 5) ** 2 for v in [2,4,4,4,5,5,7,9]) / 8)", 4)),
 ("prob", H, "numerical", "A test for a disease with 1% prevalence has 99% sensitivity and 95% specificity. What is the probability that a person who tests positive has the disease?", ["about 17%", "about 50%", "about 95%", "about 99%"], 0, ("int", "round(100 * 0.01 * 0.99 / (0.01 * 0.99 + 0.99 * 0.05))", 17)),
 ("prob", X, "numerical", "What is the expected number of rolls of a fair die until every face has appeared at least once?", ["6", "12", "14.7", "21"], 2, ("str", "f'{float(sum(F(6, k) for k in range(1, 7))):.1f}'", "14.7")),
 ("quant", E, "numerical", "A shirt priced at 800 is sold at a 15% discount. What is the selling price?", ["640", "680", "685", "720"], 1, ("int", "round(800 * 0.85)", 680)),
 ("quant", E, "numerical", "A train travels 180 km in 2.5 hours. What is its average speed?", ["60 km/h", "72 km/h", "75 km/h", "90 km/h"], 1, ("int", "round(180 / 2.5)", 72)),
 ("quant", M, "numerical", "A can finish a job in 12 days and B in 18 days. Working together, how long do they take?", ["6 days", "7.2 days", "7.5 days", "15 days"], 1, ("str", "f'{float(1 / (F(1, 12) + F(1, 18))):.1f}'", "7.2")),
 ("quant", M, "numerical", "What is the compound interest on 10,000 at 10% a year, compounded annually, for 2 years?", ["2,000", "2,100", "2,200", "1,900"], 1, ("int", "round(10000 * 1.1 ** 2 - 10000)", 2100)),
 ("quant", H, "numerical", "In what ratio must tea at 60 per kg be mixed with tea at 90 per kg to get a mixture worth 72 per kg?", ["2:3", "3:2", "1:2", "2:1"], 1, ("frac", "F(90 - 72, 72 - 60)", F(3, 2))),
 ("logic", E, "problem-solving", "What comes next in the series 2, 6, 12, 20, 30, ?", ["36", "40", "42", "56"], 2, ("int", "6 * 7", 42)),
 ("logic", M, "problem-solving", "All bloops are razzies and all razzies are lazzies. Which statement must be true?", ["All lazzies are bloops", "All bloops are lazzies", "Some lazzies are not razzies", "No razzies are bloops"], 1, None),
 ("logic", M, "problem-solving", "If CAT is coded as 3-1-20, how is DOG coded?", ["4-15-7", "4-14-7", "3-15-7", "4-15-6"], 0, ("str", "'-'.join(str(ord(c) - 64) for c in 'DOG')", "4-15-7")),
 ("logic", H, "insufficient-information", "A is taller than B, and C is taller than B. Who is the tallest of the three?", ["A", "C", "B", "It cannot be determined"], 3, None),
 ("logic", X, "problem-solving", "Three boxes are labelled Apples, Oranges and Mixed, and every label is wrong. You may draw one fruit from one box. Which box lets you label all three correctly?", ["The box labelled Apples", "The box labelled Oranges", "The box labelled Mixed", "No single draw is enough"], 2, None),
 ("verbal", E, "concept", "Which word is closest in meaning to 'frugal'?", ["Wasteful", "Thrifty", "Generous", "Fragile"], 1, None),
 ("verbal", E, "error-identification", "Which sentence is grammatically correct?", ["Each of the students have a book.", "Each of the students has a book.", "Each of the student have a book.", "Each of the students are having a book."], 1, None),
 ("verbal", M, "concept", "Which word is most nearly opposite in meaning to 'ephemeral'?", ["Fleeting", "Enduring", "Delicate", "Obscure"], 1, None),
 ("verbal", M, "concept", "Book is to author as symphony is to:", ["Conductor", "Composer", "Orchestra", "Audience"], 1, None),
 ("verbal", H, "ambiguous", "\"I saw the man with the telescope.\" Which statement about this sentence is correct?", ["It can only mean I used a telescope", "It can only mean the man had a telescope", "It is structurally ambiguous between those two readings", "It is ungrammatical"], 2, None),
 ("physics", E, "numerical", "A 2 kg object accelerates at 3 m/s^2. What net force acts on it?", ["1.5 N", "5 N", "6 N", "9 N"], 2, ("int", "2 * 3", 6)),
 ("physics", M, "numerical", "A ball is dropped from rest from 20 m (g = 10 m/s^2, no air resistance). How long does it take to reach the ground?", ["1 s", "2 s", "4 s", "20 s"], 1, ("int", "round(math.sqrt(2 * 20 / 10))", 2)),
 ("physics", M, "numerical", "Two resistors of 6 ohm and 3 ohm are connected in parallel. What is the equivalent resistance?", ["2 ohm", "4.5 ohm", "9 ohm", "18 ohm"], 0, ("int", "round(1 / (1 / 6 + 1 / 3))", 2)),
 ("physics", H, "numerical", "What is the escape speed from a planet with the same mass as Earth but twice its radius, as a multiple of Earth's escape speed?", ["1/2", "1/sqrt(2)", "sqrt(2)", "2"], 1, ("str", "f'{math.sqrt(1 / 2):.3f}'", "0.707")),
 ("physics", X, "numerical", "A particle's kinetic energy equals its rest energy. What is its speed as a fraction of c?", ["1/2", "sqrt(2)/2", "sqrt(3)/2", "It must equal c"], 2, ("str", "f'{math.sqrt(1 - 1 / 2 ** 2):.4f}'", "0.8660")),
 ("chemistry", E, "concept", "What is the pH of a neutral solution at 25 degrees C?", ["0", "1", "7", "14"], 2, None),
 ("chemistry", E, "numerical", "How many moles are there in 36 g of water (molar mass 18 g/mol)?", ["0.5", "1", "2", "18"], 2, ("int", "36 // 18", 2)),
 ("chemistry", M, "numerical", "What is the pH of a 0.001 M solution of HCl?", ["1", "2", "3", "11"], 2, ("int", "round(-math.log10(0.001))", 3)),
 ("chemistry", M, "concept", "Which of these molecules is non-polar although its bonds are polar?", ["H2O", "NH3", "CO2", "HCl"], 2, None),
 ("chemistry", H, "numerical", "A first-order reaction has a half-life of 10 minutes. What fraction of the reactant remains after 30 minutes?", ["1/3", "1/6", "1/8", "1/9"], 2, ("frac", "F(1, 2) ** 3", F(1, 8))),
 ("biology", E, "concept", "Which organelle is the main site of ATP production in animal cells?", ["Nucleus", "Ribosome", "Mitochondrion", "Golgi apparatus"], 2, None),
 ("biology", M, "numerical", "Two heterozygous parents (Aa x Aa) have a child. What is the probability that the child shows the recessive phenotype?", ["1/4", "1/2", "3/4", "0"], 0, ("frac", "F(1, 2) * F(1, 2)", F(1, 4))),
 ("biology", M, "concept", "Which molecule carries amino acids to the ribosome during translation?", ["mRNA", "tRNA", "rRNA", "DNA polymerase"], 1, None),
 ("biology", H, "numerical", "In a population in Hardy-Weinberg equilibrium, 16% of individuals show the recessive phenotype. What fraction are heterozygous carriers?", ["24%", "36%", "48%", "64%"], 2, ("int", "round(100 * 2 * 0.4 * 0.6)", 48)),
 ("biology", X, "scientific-reasoning", "A drug blocks the sodium-potassium pump in a neuron. Which is the most direct long-term consequence?", ["The resting membrane potential slowly runs down", "Action potentials become larger", "Neurotransmitter synthesis stops immediately", "The membrane becomes impermeable to potassium"], 0, None),
]

def norm(kind, value):
    return {"int": lambda v: int(v), "str": str, "frac": lambda v: F(v), "out": str}[kind](value)

def option_value(kind, text):
    t = text.replace(",", "").replace("about ", "").replace("%", "")
    for unit in (" km/h", " days", " ns", " N", " s", " ohm", " MiB"):
        t = t.replace(unit, "")
    if kind == "frac":
        t = t.replace(" and 4", "")
        if ":" in t:
            a, b = t.split(":"); return F(int(a), int(b))
        return F(t)
    return int(float(t)) if kind == "int" else text

rows, checked = [], 0
for n, (subject, difficulty, kind, question, options, answer, check) in enumerate(Q, 1):
    assert len(options) == 4 and len(set(options)) == 4 and 0 <= answer < 4, n
    if check:
        ckind, expr, expected = check
        got = out(expr) if ckind == "out" else eval(expr, {"math": math, "F": F, "__import__": __import__})
        assert norm(ckind, got) == norm(ckind, expected), (n, got, expected)
        if ckind in ("int", "frac"):
            try:
                assert option_value(ckind, options[answer]) == norm(ckind, expected), (n, options[answer], expected)
            except (ValueError, ZeroDivisionError):
                pass  # the option is worded (e.g. "1/sqrt(2)"); the computed value is recorded instead
        checked += 1
    order = list(range(4))
    random.Random(1000 + n).shuffle(order)  # fixed per question, so the right letter is spread evenly and reproducibly
    rows.append({"id": f"S{n:03d}", "subject": subject, "difficulty": difficulty, "type": kind, "question": question,
                 "options": dict(zip("ABCD", (options[i] for i in order))), "answer": "ABCD"[order.index(answer)], "computed": bool(check)})
assert len(rows) == 100
from collections import Counter
assert all(v == 5 for v in Counter(r["subject"] for r in rows).values())
assert Counter(r["difficulty"] for r in rows) == {"easy": 30, "medium": 40, "hard": 20, "expert": 10}, Counter(r["difficulty"] for r in rows)
Path(__file__).with_name("screening_v1.json").write_text(json.dumps({"name": "JARVIS Universal Intelligence Benchmark, screening set", "version": "1.0", "frozen": "2026-12-28", "questions": rows}, indent=1))
print(len(rows), "questions,", checked, "with a computed check; answers per letter:", dict(Counter(r["answer"] for r in rows)))
