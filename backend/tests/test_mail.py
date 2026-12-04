from demo.simulador import public_mail

def test_html_mail_becomes_readable_text():
    item={'id':'prueba','content_type':'text/html','body':'<html><head><title>Oculto</title><style>.foo {color:red}</style></head><body><h2>Temperatura elevada</h2><p>Equipo: Core 01</p><p>Estado: Atención &amp; revisión</p><script>no_ejecutar()</script><img src="https://example.invalid/pixel"><p>Fin</p></body></html>'}
    result=public_mail(item)
    assert result['content_type']=='text/plain'
    assert result['body']=='Temperatura elevada\nEquipo: Core 01\nEstado: Atención & revisión\nFin'
    assert result['id']=='prueba' and item['content_type']=='text/html'
def test_plain_mail_is_preserved():
    item={'body':'Equipo sin respuesta\nRevisar comunicación.','content_type':'text/plain'}
    assert public_mail(item)==item
