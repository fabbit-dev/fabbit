"""Wire the C model's GPIO outputs and the RTL's WRNF responses together."""
import os
from pathlib import Path
import subprocess
import sys

def run(driver, simulator):
    read_fd, write_fd = os.pipe()
    try:
        with subprocess.Popen(['vvp', '-i', simulator], stdin=read_fd, stdout=subprocess.PIPE) as rtl:
            os.close(read_fd)
            read_fd = -1
            with subprocess.Popen([driver], stdin=rtl.stdout, stdout=write_fd) as mcu:
                rtl.stdout.close()
                os.close(write_fd)
                write_fd = -1
                try:
                    # The full simulated contact sweep shares the CPU with native
                    # schematic and FPGA checks. Give those runs time to finish.
                    code = mcu.wait(timeout=180)
                    if code or rtl.wait(timeout=5):
                        raise RuntimeError(f'co-simulation failed; driver exit {code}')
                finally:
                    if mcu.poll() is None:
                        mcu.kill()
                    if rtl.poll() is None:
                        rtl.kill()
    finally:
        for fd in (read_fd, write_fd):
            if fd >= 0:
                os.close(fd)

if __name__ == '__main__':
    run(*(str(Path(arg).resolve()) for arg in sys.argv[1:]))
