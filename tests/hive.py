import struct


def empty():
    data = bytearray(8192)
    def put(offset, fmt, *values):
        struct.pack_into('<'+fmt, data, offset, *values)
    put(0,'4s11I',b'regf',1,1,0,0,1,5,0,1,32,4096,1)
    put(4096,'4sII',b'hbin',0,4096)
    put(4128,'i2sH',-88,b'nk',44)
    put(4148,'9I',0xffffffff,0,0,0xffffffff,0xffffffff,0,0xffffffff,120,0xffffffff)
    put(4204,'HH4s',4,0,b'ROOT')
    put(4216,'i2sHIIII',-48,b'sk',0,120,120,1,20)
    put(4240,'I',0x80000001)
    put(4264,'I',3928)
    check = 0
    for n in struct.unpack_from('<127I',data):
        check ^= n
    put(508,'I',check)
    return data
