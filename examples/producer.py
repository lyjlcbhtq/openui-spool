"""Write a complete example in small UTF-8 chunks, as a stand-in for a stream."""
from pathlib import Path
import sys
import time

program = Path(__file__).with_name("alpine.oui").read_bytes()
for position in range(0, len(program), 5):
    sys.stdout.buffer.write(program[position:position+5])
    sys.stdout.buffer.flush()
    time.sleep(.045)
