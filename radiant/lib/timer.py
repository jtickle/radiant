# Radiant - Simple Timer

import time

class Timer:

    def __init__(self):

        self.t0 = time.time()

    def done(self):

        return time.time() - self.t0
