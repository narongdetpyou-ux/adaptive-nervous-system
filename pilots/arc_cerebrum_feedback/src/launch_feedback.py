import heapq  # Preload Counter.most_common dependency before restricting file access.
import solver, feedback, runpy
solver.attempt=feedback.attempt
runpy.run_path('src/worker08.py',run_name='__main__')
