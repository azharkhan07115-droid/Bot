import pathlib,sys,tempfile,uvicorn
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from app import Settings,create_app
with tempfile.TemporaryDirectory(prefix='sarkar-ui-fixture-') as folder:
    base=pathlib.Path(folder)
    root=base/'music-bot';root.mkdir()
    (root/'README.md').write_text('# Stephen Music\n\nBuild and run your music service.\n')
    (root/'src').mkdir();(root/'assets').mkdir();(root/'manager').mkdir()
    (root/'CMakeLists.txt').write_text('cmake_minimum_required(VERSION 3.16)\n')
    config=Settings(base/'private',{'music-bot':str(root)},{},{},'http://127.0.0.1:8791',False,'test-only-console-password')
    uvicorn.run(create_app(config),host='127.0.0.1',port=8791,access_log=False,log_level='warning')
