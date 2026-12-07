import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import switchrecomp as s
s.build_runtime('gcc', sys.argv[1], False, 'x11', print)
