import fcntl,os,sys,termios
fcntl.ioctl(0,termios.TIOCSCTTY,0)
os.execv(sys.argv[1],[sys.argv[1],'-i'])
