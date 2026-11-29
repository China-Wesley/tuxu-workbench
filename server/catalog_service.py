"""Serve the catalog while an existing single-worker instance keeps its active model sessions."""
import argparse,json
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from catalog import dispatch
from store import Problem,dump,require

class CatalogHandler(BaseHTTPRequestHandler):
    def send(self,code,result):
        data=dump(result).encode()
        self.send_response(code)
        self.send_header('Access-Control-Allow-Origin',self.server.app_origin)
        self.send_header('Access-Control-Allow-Methods','POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers','Content-Type')
        self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(data)))
        self.end_headers();self.wfile.write(data)
    def do_OPTIONS(self):self.send(200,{})
    def do_POST(self):
        try:
            require(self.headers.get('Host')==f'127.0.0.1:{self.server.server_port}' and self.headers.get('Origin')==self.server.app_origin and self.headers.get_content_type()=='application/json','只接受本机工作台请求',403)
            n=int(self.headers.get('Content-Length','0'));require(0<n<=256*1024,'请求大小不符')
            if self.path.startswith('/api/engines/'):require(n<=4096,'配置请求过大',413)
            data=json.loads(self.rfile.read(n));require(isinstance(data,dict),'请求格式错误')
            if self.path=='/api/engines/storage':
                from key_store import storage_status
                return self.send(200,storage_status())
            if self.path=='/api/engines/store':
                from providers import connect_service
                return self.send(200,connect_service(data.get("provider"),data.get("key")))
            if self.path=='/api/studio/chat':

                from studio_chat import stream_http
                return stream_http(self,data,self.server.app_origin)
            if self.path=='/api/template/save':
                from serve import save
                require(data.get("kind")=="templates","仅支持保存模板")
                return self.send(200,save(data))
            if self.path in ('/api/template/analyze','/api/template/quality'):
                from serve import route
                return self.send(200,route(self.path,data))
            self.send(200,dispatch(self.path,data))
        except Exception as err:
            self.send(err.status if isinstance(err,Problem) else 400,{'error':str(err)[:300]})
if __name__=='__main__':
    options=argparse.ArgumentParser();options.add_argument('--port',type=int,default=8744);options.add_argument('--app-port',type=int,default=8743)
    arg=options.parse_args();server=ThreadingHTTPServer(('127.0.0.1',arg.port),CatalogHandler);server.app_origin=f'http://127.0.0.1:{arg.app_port}'
    server.serve_forever()
