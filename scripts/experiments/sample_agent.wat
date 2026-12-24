(module
  (memory (export "memory") 6 16)
  (data (i32.const 0) "我先听其他人的判断，再核对今天的票型。\00")
  ;; JSON begins at 8192. The simplest baseline always picks option zero.
  (func (export "decide") (param $bytes i32) (param $count i32) (result i32)
    i32.const 0))
