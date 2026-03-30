package main

import (
	"fmt"
	"net/http"
	_ "net/http/pprof"
	"time"
)

func busyWork() {
	for {
		_ = fmt.Sprintf("%d", time.Now().UnixNano())
		time.Sleep(10 * time.Millisecond)
	}
}

func main() {
	go busyWork()
	fmt.Println("Running pprof server at :6060")
	http.ListenAndServe(":6060", nil)
}